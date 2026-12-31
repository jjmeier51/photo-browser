# UI/UX patterns of phone timeline video editors (CapCut, InShot, VN, Edits, LumaFusion, Splice, iMovie, DaVinci Resolve for iPad, Adobe Premiere on iPhone) — 2025–2026

Reading notes for the report writer:

- **Source quality is uneven.** The strongest sources are (a) IMG.LY's design write-up of its own iOS timeline (a real design case study, Aug 2024), (b) Apple's and Adobe's own help pages, (c) Instagram's own Edits blog (Apr 2026), (d) TechRadar / Videomaker hands-on reviews. Most CapCut / InShot / VN interface descriptions come from third-party tutorials, not the vendors; where two tutorials disagree it is said.
- **Marked "(search snippet)"** = the claim was seen in a search result's summary and the page itself was not opened; treat as lower confidence.
- **Dates matter.** TechRadar's CapCut, LumaFusion and Resolve-for-iPad reviews are from **December 2023**; they are included because nothing newer and equally concrete was found, and are flagged each time.
- Several pages could not be opened (Android Authority's Edits review and "I am ditching CapCut", ManyChat's Edits review, a Splice blog post) — 403/404. No Reddit thread could be retrieved at all; "Reddit" evidence is therefore absent from these notes, and complaint evidence comes from Trustpilot/Sikayetvar summaries, App Store review snippets and reviewers.
- Nothing here was checked against the apps themselves. Labels and positions change between app versions (CapCut says so itself).

---

## 1. Screen layout: preview vs. timeline vs. toolbar; what collapses/expands; full-screen preview

### Takeaway
Every phone editor uses the same three-band portrait stack — preview on top, timeline in the middle, one tool row at the bottom — and the newer ones (Premiere on iPhone, IMG.LY's editor, LumaFusion) differ from CapCut mainly by letting the split between preview and timeline move: a drag slider, a collapsible timeline, or a timeline whose height grows with its content. CapCut's fixed layout and tiny tool labels are the things reviewers single out.

### Cited Findings
- **CapCut (Dec 2023 review, may be dated):** "The top third previews the project, the timeline sits below it, and a row of tools runs along the bottom"; the layout "can't be changed"; the editor is "solely designed for your device to be held in portrait orientation". — [TechRadar CapCut review, 4 Dec 2023](https://www.techradar.com/pro/software-services/capcut-review)
- **CapCut full-screen preview:** a button previews the project in landscape, playback only, no editing there. — [TechRadar CapCut review](https://www.techradar.com/pro/software-services/capcut-review); a Dec 2026 tutorial also lists a "Full screen (expand icon)" beside Play/Pause and the time display. — [Creators College, "CapCut Interface Explained", 3 Dec 2026](https://www.creatorscollege.in/blog/capcut-interface-explained)
- **CapCut top bar and transport (Dec 2026 tutorial, no app version stated):** Close (X/back arrow — project saves as a draft), a resolution control "often showing 1080P" that opens resolution and frame-rate options, Export at the top right; under the preview: Play/Pause, a time display in the form `00:05 / 00:32`, Undo and Redo (curved arrows) "in the row below the preview", and the full-screen icon. — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained)
- **Adobe Premiere on iPhone (Sept 2025):** screen splits into a top Preview and a lower Timeline with "a very handy slider to the left which lets you resize both sections"; a contextual toolbar at the bottom; top icons include an aspect-ratio control that defaults to the first clip's format; iPhone is portrait only (iPad also landscape); reviewer's words: "simple, uncluttered and clean". — [TechRadar Premiere iPhone review](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review)
- **Premiere, same slider, second reviewer:** a "clever slider lets you resize these sections" — useful when working with several layers. — [Videomaker review](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- **IMG.LY's iOS editor (design case study, 20 Aug 2024):** users can collapse the timeline at any time to focus on the canvas; left alone, the timeline **fits its contents and grows only as clips are added** — a small timeline for an empty scene, a large one for a complex scene. — [IMG.LY, "Designing a Timeline for Mobile Video Editing"](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- **IMG.LY on density:** the team chose "high information density" and fewer navigation steps, arguing hidden features suffer from low discoverability. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- **LumaFusion (Dec 2023 review, may be dated):** six selectable layouts; works in portrait and landscape on phones and tablets; "panels resizing and reorganising themselves instantly"; three areas — Preview, Timeline, and a panel for clips/titles/transitions/effects; **a miniature view of the whole project sits under the preview**, showing position and used for scrolling. — [TechRadar LumaFusion review, 1 Dec 2023](https://www.techradar.com/pro/software-services/lumafusion-review)
- **LumaFusion, newer:** an App Store reviewer praises "the Resizable UI on the latest update"; version notes list 5.3.4 (29 Oct 2025), 5.4.0 (12 Nov 2025), 5.4.1 (2 Dec 2025). (search snippet) — [App Store listing](https://apps.apple.com/us/app/lumafusion/id1062022008)
- **DaVinci Resolve for iPad (Dec 2023 review, may be dated):** Media is a button top left, Cut and Edit merged into one Cut module, Color kept, Deliver reduced to an Export button top right; about six seconds of timeline visible at once, with a smaller overview bar above the timeline for navigation. — [TechRadar Resolve for iPad review, 25 Dec 2023](https://www.techradar.com/pro/software-services/davinci-resolve-for-ipad-review)
- **Edits:** an undo arrow sits above the timeline; a green-screen button sits underneath it; app-level icons at bottom left (sticky-note "ideas", a feed of trending videos) and bottom right (Insights graph, "+" to add media), plus a record button in the bottom bar. — [Buffer, 23 Apr 2025](https://buffer.com/resources/how-to-use-instagram-edits/)

### Inferences
- A movable preview/timeline boundary (Premiere's side slider) and a timeline that sizes itself to the number of layers (IMG.LY) are the two cheapest ways to beat CapCut's fixed thirds: a one-track project gets a big preview, a five-layer project gets room to see the layers.
- A whole-project mini-map under the preview (LumaFusion, Resolve) is the pattern both "pro" apps use to solve "where am I" on a zoomed-in timeline; neither CapCut nor Edits is reported to have one.
- Undo/redo are kept in the band between preview and timeline (CapCut, Edits), i.e. reachable by thumb and always visible, not in a top bar or a menu.

### Gaps
- No source gave measured proportions (points or percentages) for any app other than TechRadar's "top third" for CapCut in 2023. Current CapCut proportions are unconfirmed.
- What CapCut's preview does when a tool panel opens (shrinks, stays, panel overlays the timeline) was not found in any source — unconfirmed.
- InShot's, VN's and Splice's layouts were not described concretely by any source opened; only that InShot keeps "basic tools displayed on the main screen" with a single linear track (search snippet, [Filmora](https://filmora.wondershare.com/video-editor-review/inshot-vs-capcut.html)) and that a VN tutorial puts a toolbar **above** the timeline (search snippet, low-quality sources; unconfirmed).
- iMovie's project-editor layout was not covered by the Apple page opened (that page is about Magic Movie / storyboard clips).

---

## 2. Toolbar hierarchy: how many tools are organised, labels and icons, contextual change, finding an unknown tool

### Takeaway
The dominant pattern is a **two-state, selection-driven bottom bar**: with nothing selected it offers things to *add* (audio, text, overlay, stickers, captions…); tap a clip and the same bar becomes that clip's tools (split, speed, volume, delete…), with a back arrow at its left end or a tap on empty timeline to return. Premiere adds a third state (tap an edit point → transitions). Nobody was found to offer in-editor tool search; Edits' stated plan for 2026–27 is pinning favourite tools, which is the vendors' own admission that a long scrolling row doesn't scale.

### Cited Findings
- **CapCut, nothing selected (order as listed by a Dec 2026 tutorial, which warns "names and order can shift between updates"; swipe sideways for more):** Edit · Audio · Text · Stickers · Overlay · Effects · Filters · Adjust · Aspect ratio · Canvas/Background. "Edit" opens the clip tools for the clip under the playhead. — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained)
- **CapCut, clip selected:** tapping a clip "gives it a white border" and switches the toolbar to clip tools — Split, Speed, Volume, Animations, Delete are named, plus Crop, Replace, Duplicate, Filters, Adjust, Mask "plus more" (full order not given). Return by tapping an empty part of the timeline or "the back arrow at the left end of the toolbar". — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained)
- **CapCut, corroboration:** "On mobile, tools appear in a scrollable row under the timeline"; "the bottom toolbar is where every editing action lives". (search snippet) — [Hollyland guide](https://www.hollyland.com/blog/topics/capcut-video-editing)
- **CapCut labels are too small on a phone:** the bottom-toolbar labels use "extremely fine print", hard to read on a phone, "perfect on a tablet". (Dec 2023) — [TechRadar CapCut review](https://www.techradar.com/pro/software-services/capcut-review)
- **CapCut moves things between updates and has no in-app answer for it:** CapCut's own help article (7 Jan 2026) says that after an update tools, buttons or menus may be "moved, redesigned, or reorganized", and tells users to restart, check the main menu/toolbar/settings, "use the search or help function, if available", update, or contact support. It names no menu and no "all tools" screen. — [CapCut Help Center](https://www.capcut.com/help/capcut-ui-update-changes)
- **Edits, clip selected — full tool order as listed Apr 2025:** Split, Volume, Adjust, Speed (up to 10×), Delete, Filters, Green screen, Effects, Voice FX, Extract audio, Mirror, Replace (keeps the original length), Slip, Duplicate. — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)
- **Edits, nothing selected:** Audio, Text, Voice, Captions, Overlay, Sound FX, Cutout, Sticker. "Tapping a clip highlights it and shows its clip tools. With no footage selected, the add-element tools appear." — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)
- **Edits roadmap (Instagram's own post, 22 Apr 2026):** year-two plans include "pinning favorite tools", making "most tools customizable", and "projects that start with your setup ready"; the app shipped "over 130 new features with weekly updates" in its first year. — [Edits blog, one-year anniversary](https://edits.instagram.com/blog/edits-one-year-anniversary/)
- **Premiere on iPhone — three bar states:** by default the bar adds clips, audio and titles; "tapping a clip shows adjustment tools, and tapping an edit point shows transitions". — [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review). Videomaker: "No hunting through menus either." — [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- **IMG.LY replaced one floating "Add" button with separate buttons per asset type** (stickers, text…) in the bar under the timeline, for discoverability. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- **iMovie (Magic Movie / storyboard clip editor):** a row of labelled buttons at the bottom — Edit, Speed, Cinematic, Delete are named — and choosing Edit reveals three explicit buttons under the clip: **Trim from Start**, **Split**, **Trim from End** (each acts at the playhead). — [Apple iMovie for iPhone guide](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)
- **LumaFusion:** double-tapping a clip opens its adjustable parameters (a separate editor rather than a bar state); one reviewer complaint is an avoidable extra tap — you must select "original" in the colour filters before a clip's colour parameters can be reached. (Dec 2023) — [TechRadar LumaFusion review](https://www.techradar.com/pro/software-services/lumafusion-review)
- **InShot:** "Genuinely simple. Trimming, music, text, and stickers are all a tap or two away"; a first decent edit "in under ten minutes". — [Pixflow, 30 Dec 2026](https://pixflow.net/blog/best-mobile-video-editing-apps/)
- **A complaint about depth:** one Trustpilot reviewer says finding the right option in CapCut means combing through many menus. (search snippet; other reviewers call the interface simple — mixed evidence) — [Trustpilot](https://www.trustpilot.com/review/www.capcut.com?page=10)

### Inferences
- The "add things" bar vs. "act on the selection" bar is now a convention users arrive already knowing (CapCut, Edits, Premiere, iMovie's clip editor all do it). Departing from it costs learnability; the room for improvement is inside it: legible labels, a stable order, and fewer items per state.
- Edits' selected-clip row has 14 items and CapCut's is longer; both are a horizontally scrolling strip in which the far end is invisible. The vendors' own next steps (Edits: pin favourites, customise tools) and CapCut's "features moved" help page both point at the same weakness: no user-controllable order and no way to look a tool up by name.
- Premiere's "tap the cut point to get transitions" removes a tool from the bar entirely by putting it on the object it belongs to; iMovie's three explicit trim/split buttons do the same for the playhead. These object-anchored controls are the main alternative to a longer bar.
- Since no app was found with tool search or an "all tools" grid in the editor, either would be a differentiator rather than a convention — it should be additive (a last item in the row), not a replacement for the row.

### Gaps
- **Unconfirmed:** whether current CapCut has an in-editor search, an "all tools" sheet or a customisable toolbar. CapCut's own help page says only "use the search or help function, if available" and names nothing.
- No source described how any app **badges or orders** tools by frequency, or how deep CapCut's sub-levels go (e.g. Text → Style → Font) with exact taps. Tap counts in general were not published anywhere found.
- VN's, InShot's and Splice's toolbar structure (levels, labels, order) was not found in a reliable source.
- Icon-only vs. icon+label policy per app was not documented; only CapCut's (icon + very small label) is attested, and that from 2023.

---

## 3. Timeline interaction: selecting, trimming, splitting, reordering, zoom, layers, playhead and time

### Takeaway
The shared grammar is: tap to select (the clip gets a frame and handles), drag handles to trim, move the *timeline* under a fixed playhead then tap Split, touch-and-hold to lift and reorder, pinch to zoom. The detail that separates a precise-feeling editor from a fiddly one is documented best by IMG.LY: handles with an oversized hit area that only exist on the selected clip, snapping (to clips, playhead, start/end — visible targets only) with a haptic notch and a dotted guide, a live trim preview on the canvas, and a selected-clip duration label.

### Cited Findings
**Selection**
- CapCut: tapping a clip gives it a white border and swaps the toolbar. — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained)
- iMovie: the tapped clip "becomes outlined in yellow". (search snippet) — [Apple iMovie guide](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)
- IMG.LY: selected clips get a "bold blue frame" with large handles on each side; a selected clip shows a duration label, with one fractional digit under 10 seconds (e.g. "4.2s"). — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- A web/touch editor's implementation note: handles react only on the *selected* clip, "so a tap selects the clip rather than accidentally trimming it". (search snippet, open-source PR — implementation reference, not research) — [GitHub PR, Montage](https://github.com/AtelierSuite/Montage/pull/41)

**Trim handles and hit areas**
- IMG.LY: handles sit **outside** the clip's edges; because that hid the clip's true length they added triangular indents pointing at the real start and end; the hit area is "more than twice the visual width of the handle". — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- IMG.LY: the comfortable tap size is about one square centimetre = the 44 × 44 pt iPhone default; testing showed they could go slightly smaller because video editing is a focused task; no sizes hard-coded, text scales with accessibility settings. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- IMG.LY: clips with finite footage (video, audio) show a **ghost outline with "marching ants"** of the available footage while being resized; extensible clips (text, stickers) don't; the handle icon changes from an outward chevron to a vertical line when the clip can't be lengthened. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- iMovie says the same thing in words only: "If the handle won't move while lengthening, there are no more video frames on that end"; tip: drag the handle back and forth to test lengths, then release. — [Apple iMovie guide](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)
- Open-source mobile editors' numbers: a 24 dp pill grip inside a 48 dp touch target (Android); a solid 16 pt grip at each end of the selected clip inside the existing touch area (mobile). (search snippets; implementation references) — [GitHub PR, drivelift-android](https://github.com/umairgemini1192-netizen/drivelift-android/pull/266); [GitHub PR, Veyrnox](https://github.com/aljobson/Veyrnox.ai/pull/3701)
- Premiere on iPhone: tap a clip to see trimming tools, with "arrows to achieve frame-accurate results"; TechRadar praises "surprising frame-accurate precision". — [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/); [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review)

**Trim preview**
- IMG.LY: while a handle is dragged the playhead can't follow, so "a temporary overlay with its own playback time appears on the canvas", showing the frame at the edge being trimmed; on release the preview returns to the normal playback position. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)

**Snapping and haptics**
- IMG.LY: clips snap "to other clips, to the playhead, and to the start and the end of the timeline"; animated dotted lines show the snap target; haptic feedback feels "like a notch snapping into a detent"; **only snap points visible in the viewport count** — early versions snapped to off-screen points and confused users. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- Premiere: clips can be dragged and "snap into place". — [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- An open-source editor's issue proposes snapping with "a catch distance and a dead zone so the user can break free". (search snippet; implementation reference) — [GitHub issue, divine-mobile](https://github.com/divinevideo/divine-mobile/issues/10345)

**Splitting**
- CapCut/Edits convention: select the clip, move the playhead to the cut point, tap Split (scissors on mobile). — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained); (search snippet) [Lilach Bullock](https://www.lilachbullock.com/how-to-split-a-clip-in-capcut/)
- iMovie (project timeline): tap the clip, "then swipe down over the playhead to split the clip, as if you were using your finger to slice through it"; the playhead must not be at the very beginning of the clip. (search snippet of Apple's page) — [Apple iMovie guide](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)
- iMovie (clip editor): three buttons under the clip — Trim from Start / Split / Trim from End — acting at the playhead, i.e. "delete everything before here" in one tap. — [Apple iMovie guide](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)

**Reordering**
- Edits: "Tap and hold a clip, then keep holding while dropping it into a new position." — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)
- VN: long-pressing a clip is for rearranging, not trimming. (search snippet, low-quality sources) — [TechYorker](https://techyorker.com/vn-video-editor-tutorials-how-to-import-edit-add-music-transitions-effects-texts/)
- Premiere: dragging a clip reorders the others automatically, compared to Final Cut's magnetic timeline; layers reorder by drag and drop. — [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review); [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- LumaFusion: first video layer is "magnetic" — deleting a clip shifts later clips left; the App Store listing describes "track-based and magnetic timeline" with insert/overwrite, linking, locking, hiding. — [TechRadar LumaFusion review](https://www.techradar.com/pro/software-services/lumafusion-review); (search snippet) [App Store](https://apps.apple.com/us/app/lumafusion/id1062022008)

**Zoom**
- Pinch on the timeline to zoom in CapCut, Premiere and iMovie ("pinch open in the timeline to trim more precisely"; zooming doesn't change a clip's duration). — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained); [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/); (search snippet) [Apple Education](https://education.apple.com/learning-center/T022038A-en_US)
- **Absence of pinch-zoom is a headline complaint:** Resolve for iPad (2023) — "Can't zoom in or out of the Timeline", pinch-to-zoom "sorely missed". — [TechRadar Resolve review](https://www.techradar.com/pro/software-services/davinci-resolve-for-ipad-review)
- Conflict worth noting: Buffer describes Edits' pinch direction as "pinch fingers together to zoom in … pull them apart to zoom out", the reverse of every other source; likely a wording slip — unconfirmed. — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)

**Layers on the timeline**
- CapCut: music, text, stickers and overlays "appear as coloured strips above or below the main track"; the main track has a "+" at its right end to append clips, and left-side controls "Mute clip audio" and "Cover". — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained). Filmora calls it "a color-coded, multi-track timeline". (search snippet) — [Filmora](https://filmora.wondershare.com/video-editor-review/inshot-vs-capcut.html)
- Premiere: layers are not numbered; new ones appear as needed. — [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review)
- LumaFusion: up to six video and six audio tracks. — [TechRadar LumaFusion review](https://www.techradar.com/pro/software-services/lumafusion-review)
- VN: the audio **waveform** shows the "bumps" so you can cut exactly where speech starts and stops — called a major time-saver for talking-head edits. — [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/)
- CapCut captions: edited by tapping the subtitle in the timeline, then the text in the preview. (Dec 2023) — [TechRadar CapCut review](https://www.techradar.com/pro/software-services/capcut-review)
- CapCut: with a clip, text or sticker selected, "tap or pinch on the preview to move, resize, or rotate it". — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained)
- Edits limitation users disliked: cutouts "always sit on top of everything in the timeline" and can't go under text. — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)

**Playhead, ruler and time**
- CapCut: "a thin white vertical line"; most tools act at its position; time shown as elapsed / total. — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained)
- IMG.LY ruler: small dots subdivide the numeric labels (at full zoom, 5-second labels with four dots between = one per second); short labels (5s, 10s, 30s) under a minute and clock-style (1:00, 1:30) above; localised with iOS number formatters; the playhead timecode **rounds seconds down** ("Five seconds do not count as five seconds until they have elapsed in their entirety"). — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- Apple's guidance quoted by IMG.LY: editor timelines are "universally left-to-right" even when the rest of the interface mirrors for right-to-left languages. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)

**Gesture arbitration**
- IMG.LY: five gestures share the timeline — horizontal scroll (time), vertical scroll (tracks), drag a selected clip (move), drag handles (trim), pinch (zoom); pure SwiftUI gestures could not be harmonised, so they used SwiftUIIntrospect and UIGestureRecognizers. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- Engineering framing: "each gesture produces a transaction; commit on gesture end" (so one drag = one undo step); undo as a stack of forward/inverse operations; thumbnails and waveforms cached separately from the preview. — [TechInterview system-design write-up](https://www.techinterview.org/post/3233475322/mobile-system-design-video-editor-capcut-imovie/)

### Inferences
- "Move the timeline, not the playhead" (fixed centre playhead) plus "handles only on the selected clip" is the combination that prevents the accidental-trim problem Videomaker reports in Premiere (see §7): a first touch on an unselected clip can only select.
- IMG.LY's trim-preview overlay answers the commonest precision complaint without a magnifier: the user watches the exact frame at the edge being dragged. No source described a loupe/magnifier in any of the named apps, so a magnifier is not an established convention here — the live edge frame is.
- Haptics are documented as a *snap* signal (IMG.LY) rather than a continuous scrub tick; the rule "snap only to what is on screen" is a concrete, tested finding worth copying verbatim.
- Three "delete to here" affordances exist beyond plain Split: iMovie's Trim from Start / Trim from End buttons. They turn the two-step "split, select the scrap, delete" into one tap and are cheap to add to a selected-clip bar.
- Showing remaining footage as a ghost while trimming, and changing the handle glyph when no footage is left, tells the user *why* a handle stopped — iMovie only explains this in its manual.

### Gaps
- No source confirmed whether CapCut, InShot, VN, Edits or Splice give haptic feedback on snapping, or the snap rules they use. Unconfirmed for all five.
- No source described a magnifier/loupe or a "fine scrub" mode (e.g. slower scrubbing when the finger moves away vertically) in any named app.
- VN's trim method is described inconsistently by the tutorials found (tap the clip vs. drag edges vs. a [Trim] button); VN's own help page (vlognow.me/help/getting-started/editing-101/) was not opened. VN "keyframes adjustable to 0.05-second precision" appeared only in a search snippet of a comparison article, source page unidentified — unconfirmed.
- How each app handles **overlapping** text/sticker layers (auto-new-row vs. push) and whether rows can be collapsed was not found.
- Splice and InShot timeline behaviour: nothing concrete found.

---

## 4. Tool panels: sliders, preset strips, apply-to-all, compare, reset, confirm/cancel

### Takeaway
Evidence here is thinner than for timelines. What is attested: "apply to all" exists in CapCut, Premiere and InShot (InShot's version is the most learnable — a single tick applies to this clip, a **double tick** applies to every clip); iMovie puts a Reset button beside the slider; and the two gestures users already bring from photo editing — double-tap a slider to reset, press and hold the picture to see the original — are documented conventions in Lightroom mobile, not confirmed in any of the video editors.

### Cited Findings
- **InShot's confirm convention:** a single checkmark applies a change to the current clip; a **double checkmark** applies it to all clips (e.g. Volume → double checkmark removes audio from every clip; transitions: pick style, set duration with the slider, tap the tick). (search snippet; most of these guides are roughly 3–4 years old, the transitions guide the most recent) — [Filmora InShot transitions guide](https://filmora.wondershare.com/mobile-editing-tips/inshot-transition.html); [TechBloat InShot tutorial](https://www.techbloat.com/how-to-use-inshot-app-to-edit-videos-a-complete-tutorial.html)
- **Premiere on iPhone:** Transitions and Adjust offer an "apply to all" button; clip tools are "reached through icons and sliders"; a Color tab has sliders for temperature, tint, vibrance, saturation, with Lightroom presets and curves for more; Enhance Speech has sliders for how much background to keep. — [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review); [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- **CapCut:** guides say the Filters option has an "Apply to all" button, and one says "tap the checkmark to apply" and "under Adjust, tap Reset if it is there"; another says that without a reset control you set each slider back to 0. Positions not described; guides disagree. (search snippets, third-party) — [capcutguide.com](https://capcutguide.com/capcut-color-correction/); [videowizardtools.com](https://videowizardtools.com/can-you-take-a-filter-off-a-capcut-template/)
- **CapCut "apply to all" can fail silently enough to need a help page:** CapCut's Help Center has an article titled 'What Should I Do When "Apply to All Captions" Doesn't Work in Automatic Subtitling?'. (search result title only; page not opened) — [CapCut Help Center](https://www.capcut.com/help/fix-apply-to-all-captions-error)
- **iMovie:** Speed slider — left to slow (minimum 1/8×), right to speed up (maximum 2×) — with "the Reset button to the right of the slider"; destructive actions rely on a visible Undo ("To undo, tap the Undo button at the top of the screen") rather than a confirmation. — [Apple iMovie guide](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)
- **Photo-editing conventions users bring with them (Adobe's own gesture reference for Lightroom mobile):** "Reset slider value to default" = double-tap the slider thumb; before/after = press and hold the photo. — [Adobe Help, Lightroom mobile gestures](https://helpx.adobe.com/lightroom/mobile/get-started/gesture-controls-in-lightroom-for-mobile.html). Digital Trends describes tap-and-hold-for-original as common across mobile editing apps. (search snippet) — [Digital Trends](https://digitaltrends.com/photography/lightroom-shortcuts-ipad-mobile)
- **The convention is fragile when it breaks:** Adobe community threads report double-tap reset failing after an Android Lightroom update, and a haptic-response regression fixed in a May 2025 release — i.e. users notice and report when these stop working. (search snippet) — [Adobe Community](https://community.adobe.com/questions-680/sliders-are-not-resetting-back-to-0-when-i-double-tap-on-the-screen-929608)
- **LumaFusion:** custom presets can be saved, exported and imported; most parameters can be keyframed. (Dec 2023) — [TechRadar LumaFusion review](https://www.techradar.com/pro/software-services/lumafusion-review)
- **Edits, labelled preset strips:** about 50 fonts sorted into named categories ("Simple", "Bold", "Handwritten"); about 50 sound effects in categories with icons; some filters are "subtle enhancers rather than heavy effects". — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)
- **Edits "Replace" keeps the original clip's length; "Slip" is a first-class clip tool** (changing which part of the source shows without moving the clip). — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)
- **An open-source CapCut-style editor's panel (pattern reference, not CapCut):** an Adjust sheet with one slider for the selected adjustment, plus Reset and Apply to all. (search snippet) — [GitHub PR, trimo](https://github.com/nexckycort/trimo/pull/301)

### Inferences
- Two confirm models coexist: **tick to commit a panel** (CapCut, InShot) and **auto-apply with a visible Undo** (iMovie). With a transaction-per-gesture undo stack (§3), auto-apply + undo needs one tap fewer per adjustment and removes the "did I lose it by tapping away?" ambiguity; a tick is still useful where the panel has an "apply to all" branch.
- InShot's single tick / double tick is the most compact "this clip / every clip" affordance found; CapCut's and Premiere's labelled "Apply to all" button is more discoverable for first-time users. A labelled button that sits beside the tick covers both.
- Because double-tap-to-reset and hold-to-compare are documented habits from the most-used photo editor, supporting them costs little and matches expectation — but they are invisible, so a visible per-tool Reset (iMovie's placement: at the end of the slider) should exist as well.
- Category headings on preset strips (Edits' fonts and sound effects) are the attested answer to long strips; no source showed search inside a preset strip.

### Gaps
- **Unconfirmed for every named video editor:** value bubble above the slider thumb, centre detent with haptic on bipolar sliders, double-tap to reset, press-and-hold compare. None of the sources opened describes these for CapCut, InShot, VN, Edits, Splice, LumaFusion, iMovie or Premiere. The search for CapCut's hold-to-compare found nothing confirming it.
- Whether filter/effect strips show **live thumbnails of the user's own frame** (vs. stock sample images) in each app — not found.
- Exact position of tick / cross / reset / apply-to-all in CapCut's panels — not found in any source; the third-party guides conflict.
- No published guidance specific to video-editor sliders from Nielsen Norman Group or similar was found (not searched exhaustively).

---

## 5. Onboarding and discoverability: first-run, empty states, hints, templates, undo/redo

### Takeaway
The current apps onboard through the **home screen**, not through coach marks inside the editor: a row of task shortcuts ("new project from Photos", captions, extract audio…), a few tutorials on first launch, and templates. Edits' most interesting idea is that a template opens as an ordinary project so the user can see how it was built. No source describes in-editor coach marks or tooltips in any of these apps.

### Cited Findings
- **Premiere on iPhone:** first launch shows a few tutorials and **a row of eight icons** that start a project (from scratch, or from Photos clips) or open single-purpose tools (extract audio, add captions, AI generation); existing projects appear as large thumbnails; usable without an Adobe ID. — [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review)
- **Premiere:** start = tap "New Project from Photo Library", then pick clips **and their order** for the timeline. — [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- **CapCut:** home has "New project", "Your projects" (drafts), templates and other tabs; no account needed, footage can be imported immediately (2023); launch shortcuts in 2023 included Ad Maker, Product Photo and Retouch — TechRadar scored "Shortcuts" 2/5 and objected that they demanded access to the whole photo library for "no technical reason". — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained); [TechRadar CapCut review, Dec 2023](https://www.techradar.com/pro/software-services/capcut-review)
- **CapCut closes to a draft automatically** (Close/back saves the project as a draft). — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained)
- **Edits templates:** "Tapping a template opens its project file, so users can see how it was made" — including whether it uses trending audio — and adapt it. — [Edits blog, 22 Apr 2026](https://edits.instagram.com/blog/edits-one-year-anniversary/)
- **Edits features that came from creator feedback:** an in-app teleprompter (text size and scroll speed adjustable while recording), because creators found it hard to read scripts from notes while filming; an Ideas tab holding saved reels/audio, sticky notes and an inspiration feed. — [Edits blog](https://edits.instagram.com/blog/edits-one-year-anniversary/)
- **Edits shortcut into a project:** from a saved reel, "Use audio" starts a new project with that audio already on the timeline. — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)
- **LumaFusion:** built-in tutorials help new users; but "If you have never edited before, LumaFusion can feel overwhelming". — [TechRadar LumaFusion review](https://www.techradar.com/pro/software-services/lumafusion-review); [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/)
- **Undo/redo placement:** CapCut — curved arrows in the row under the preview; Edits — an undo arrow above the timeline; iMovie — Undo at the top of the screen. — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained); [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/); [Apple iMovie guide](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)
- **Discoverability principle (IMG.LY):** hidden features suffer low discoverability, so prefer more visible buttons over fewer navigation steps hidden behind one. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- **Empty state as a design case (IMG.LY):** an empty scene shows a *small* timeline rather than a large blank one. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- **Usability study (academic, Indonesian, student sample):** usability testing of CapCut reported mean scores of 2.94 (UI) and 2.90 (UX), both "good". (search snippet; paper not opened, scale and sample size not verified) — [Universitas Dharmawangsa journal](https://jurnal.dharmawangsa.ac.id/index.php/device/article/download/9085/pdf)

### Inferences
- A first-run that asks "what do you want to do?" with five to eight task tiles, each landing in the editor with the right panel already open (captions, extract audio, clip from Photos), replaces a tutorial for most people — the user learns the bar by arriving in it.
- "Templates are just projects you can open" (Edits) doubles as onboarding: it shows where layers, text and effects live in a finished example.
- Undo is treated as a primary, always-visible control in all three apps where its position is attested; none hides it in a menu.

### Gaps
- No source describes coach marks, tooltips, first-use hints or an in-editor empty-state message for any named app. Whether CapCut / Edits / VN show them is unconfirmed.
- Whether any app shows a multi-step **undo history list** or gesture undo (three-finger swipe) — not found.
- InShot, VN, Splice onboarding — not found.

---

## 6. Export flow and feedback

### Takeaway
Export is a top-right button everywhere; the best-reviewed flows expose two or three choices (resolution, frame rate) on a control that is visible *before* export, save to Photos, and then offer one-tap posting. The documented failures are an export that blocks the app, settings that can only be changed elsewhere, and — worst — a paywall that appears only at export.

### Cited Findings
- **CapCut:** the resolution indicator sits in the top bar next to Export ("often showing 1080P"), opening resolution and frame-rate options; in 2023 that was 480p up to 2K/4K and 24–60 fps; exports go to TikTok directly or to the Photos library. — [Creators College](https://www.creatorscollege.in/blog/capcut-interface-explained); [TechRadar CapCut review, Dec 2023](https://www.techradar.com/pro/software-services/capcut-review)
- **Premiere on iPhone:** exports are "quick", with "one-tap publishing to TikTok, Instagram or YouTube"; quality is "only low, medium or high" with no format choice (a complaint); projects save locally by default, optional cloud sync; second route = send the project to desktop Premiere via the cloud. — [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/); [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review)
- **Edits:** export up to 4K with no watermark; the video saves to the camera roll and the user is then prompted to post to Instagram or Facebook. — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/)
- **VN:** Export is "usually located in the top-right corner"; it opens an export panel with all output settings; settings are auto-detected from the first imported clip. (search snippet, low-quality sources) — [TechYorker](https://techyorker.com/vn-video-editor-tutorials-how-to-import-edit-add-music-transitions-effects-texts/)
- **LumaFusion (2023):** save to Photos, upload to cloud storage, or publish directly to YouTube or Vimeo. — [TechRadar LumaFusion review](https://www.techradar.com/pro/software-services/lumafusion-review)
- **Resolve for iPad (2023) — what not to do:** "Few options when it comes to exporting"; project parameters can't be changed from the export window (only in Settings); **export takes over the app — nothing else can be done until it finishes**. — [TechRadar Resolve review](https://www.techradar.com/pro/software-services/davinci-resolve-for-ipad-review)
- **Engineering expectations:** export is offline, full quality, "can take longer than the clip duration on heavy edits"; show "progress on export; allow cancel"; resume is not typically supported. — [TechInterview](https://www.techinterview.org/post/3233475322/mobile-system-design-video-editor-capcut-imovie/)
- **Paywall at export (CapCut):** a user reports a finished project blocked by a Pro-usage error even after removing every Pro effect they could find; suggested workarounds were duplicating the project, clearing the cache, or turning off "Export without watermark". — [EditGuides community thread](https://www.editguides.com/community/capcut/didnt-use-pro-but-cant-save-because-accidentally-used-pro-even-though-ive-unused-the-features-to-all-of-my-clips/). Review sites disagree on whether closing the prompt on mobile still exports with a watermark. (search snippets) — [Novoads](https://novoads.ai/en/blog/capcut-review); [Toolfolio](https://toolfolio.com/articles/is-capcut-still-free-in-2027-free-vs-pro-limits-watermarks-and-the-best-free-capcut-alternatives-for-creators)

### Inferences
- Keeping the output size visible in the editor's top bar (CapCut's "1080P" chip) means the export screen has nothing left to ask — tap Export, watch progress, done. It also avoids Resolve's "wrong setting, go back to Settings" trap.
- The end-of-export screen is a share sheet in every well-reviewed app (TikTok/Instagram/YouTube in one tap). For an app whose output goes somewhere specific, that destination should be the primary button on the finished screen.
- Anything that can stop an export (missing source, unsupported effect) should be flagged on the timeline item **before** the user presses Export; CapCut's "leftover Pro flag" complaint is the cautionary case of an export-time-only error the user cannot locate.

### Gaps
- No source describes what any app's export **progress screen** looks like (percentage, preview thumbnail, time remaining, "don't lock your screen" warnings) or whether export continues in the background. Unconfirmed for all apps.
- InShot, Splice and iMovie export flows were not found in the sources opened.

---

## 7. Known usability complaints (to avoid)

### Takeaway
The loudest complaints are not about layout but about trust: features moving between updates, formerly free tools going behind Pro, and paywalls that surface at export. Purely interactional complaints are fewer but specific: tiny toolbar labels (CapCut), over-sensitive drags that move or resize the wrong thing (Premiere), missing timeline zoom (Resolve), playback that jumps or desyncs (Edits), extra taps to reach a parameter (LumaFusion), and "overwhelming" density for newcomers (LumaFusion, Resolve).

### Cited Findings
**Precision, accidental input, small targets**
- Premiere on iPhone: the touchscreen can be "a little too sensitive at times" — it's "easy to accidentally move a clip or resize it" when you meant to do the other. — [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- CapCut: toolbar labels in "extremely fine print" on phones (2023). — [TechRadar CapCut review](https://www.techradar.com/pro/software-services/capcut-review)
- Resolve for iPad: no pinch-zoom on the timeline, ~6 seconds visible; "complex", newcomers "could feel a little overwhelmed" (2023). An earlier reviewer said many interface elements seem small for touch and only trimming was adapted for it. (the latter a search snippet) — [TechRadar Resolve review](https://www.techradar.com/pro/software-services/davinci-resolve-for-ipad-review); [ProVideo Coalition](https://www.provideocoalition.com/kicking-the-tires-resolve-for-ipad/amp/)
- LumaFusion: "Extra taps occasionally needed"; "can feel overwhelming" for first-time editors. — [TechRadar LumaFusion review](https://www.techradar.com/pro/software-services/lumafusion-review); [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/)
- InShot: mixing video, photo and collage editing keeps it simple "but can make complex timelines fiddly"; less timeline control for long-form than VN or LumaFusion. (first a search snippet of vendor content from Splice) — [Splice blog](https://spliceapp.com/blog/what-is-better-than-inshot); [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/)
- CapCut: multi-track edits can feel "cramped"; "clumsy" on long-form edits. — [eesel.ai review roundup](https://www.eesel.ai/blog/capcut-reviews)
- VN: "feature-rich … but with a busier interface". (search snippet, vendor content from a competitor) — [Splice blog](https://spliceapp.com/blog/which-editor-is-better-than-vn)

**Playback and state bugs users notice**
- Edits (App Store reviews): audio cutting off between frames, the picture freezing while the timeline keeps moving, captions not saving, playback jumping back to the start of the timeline, heavy lag. (search snippets) — [App Store, Edits](https://apps.apple.com/us/app/id6738967378)
- Premiere on iPhone (App Store reviews): playback lag in the timeline view; projects reopening at the start of the timeline instead of where the user left off; "oversimplified" versus desktop. (search snippets) — [App Store, Premiere](https://apps.apple.com/us/app/id6742757464)
- Edits at launch: the filmstrip-style timeline "took some getting used to". (search snippet; page returned 403) — [Android Authority](https://www.androidauthority.com/instagram-edits-app-reels-3559355)

**Missing or hidden features**
- Edits: only the provided fonts; limited effects; no keyframes at launch; cutouts can't sit under text; live green-screen recordings can't be edited afterwards; a reviewer could not find a feedback tab. — [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/); (search snippets) [Lia Haberman](https://liahaberman.substack.com/p/icymi-instagrams-new-edits-app-is)
- Premiere: "a paltry number of transitions"; audio has "no real fine-tuning". — [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review); [Videomaker](https://www.videomaker.com/reviews/software/adobe-premiere-for-iphone-review-a-step-up-for-mobile-editing/)
- LumaFusion: manual captions only. — [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/)

**Things moving**
- CapCut publishes a help page (7 Jan 2026) on why "feature locations or the UI" changed after an update. — [CapCut Help Center](https://www.capcut.com/help/capcut-ui-update-changes)

**Paywall, badges, ads, watermark**
- CapCut: "almost every feature now requires Pro" (Jan 2025 complaint); templates, effects, transitions and adding audio "once free … now locked"; export reportedly became Pro-gated for one user "no warning, no proper announcement" (May 2025). (search snippets) — [Sikayetvar](https://www.sikayetvar.com/en/capcut-us/capcut-locked-everything-behind-pronow-we-cant-use-basic-features); [Sikayetvar](https://www.sikayetvar.com/en/capcut-us/capcut-now-forces-me-to-upgrade-to-pro-just-to-export-videos-after-4-months-free)
- CapCut Trustpilot rating cited as 1.2/5, dominated by billing/cancellation/support complaints; pricing described as "a puzzle" (Pro listed at $19.99/month or $179.99/year). — [eesel.ai](https://www.eesel.ai/blog/capcut-reviews); prices corroborated by [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/)
- CapCut: transitions "most free and some marked Pro" mixed in one list (2023). — [TechRadar CapCut review](https://www.techradar.com/pro/software-services/capcut-review)
- InShot free: "a watermark and the occasional ad"; watch-an-ad unlocks. — [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/)
- Praise by contrast: VN — "No watermark, genuinely free"; Edits — 4K, no watermark; Premiere — "Most tools are free". — [Pixflow](https://pixflow.net/blog/best-mobile-video-editing-apps/); [Buffer](https://buffer.com/resources/how-to-use-instagram-edits/); [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review)

**Privacy**
- CapCut's home shortcuts wanting the whole photo library (2023). — [TechRadar CapCut review](https://www.techradar.com/pro/software-services/capcut-review)

**What reviewers praise (the counterweight)**
- CapCut mobile: "incredibly straightforward", easy to start without tutorials; auto captions "incredibly accurate". — [eesel.ai](https://www.eesel.ai/blog/capcut-reviews); [TechRadar CapCut review](https://www.techradar.com/pro/software-services/capcut-review)
- Edits: Planoly preferred its interface to CapCut's or InShot's — smoother, more beginner-friendly; an App Store reviewer found the timeline precise. (search snippets) — [Planoly](https://planoly.com/blog/instagrams-edits-app-review)
- Premiere: "a pleasure to edit with"; smooth on a seven-year-old iPhone XS. — [TechRadar](https://www.techradar.com/pro/software-services/adobe-premiere-iphone-video-editing-app-review)

### Inferences
- An editor with no paywall, no ads and no watermark has already removed the single largest class of complaint; what is left to get right is the smaller, interactional list: legible labels, drags that can't hit the wrong target, zoom everywhere, playback that never loses its place, reopening a project where it was left.
- "Reopens at the start" and "playback jumps back to the start" are reported for two different apps — remembering playhead position and zoom per project is a cheap, noticed nicety.
- Stability of position matters as much as the layout itself: CapCut needs a help article because tools moved. A toolbar whose order the user controls (or that never reorders itself) avoids it.

### Gaps
- **No Reddit thread was retrieved** (searches returned none; r/CapCut, r/VideoEditing, r/LumaFusion content is therefore not represented). Complaint frequency cannot be ranked from the evidence here.
- "Accidental taps on Pro-badged tools" as a distinct complaint was not found stated directly; the nearest evidence is the leftover-Pro-flag export thread.
- Two reviews that likely held detailed complaints could not be opened (Android Authority "I am ditching CapCut", ManyChat's Edits review — 403).
- Splice-specific complaints: none found. Splice evidence is only its own marketing blog.

---

## 8. Published UX research, teardowns and design case studies

### Takeaway
There is one genuinely useful design case study — IMG.LY's write-up of designing its iOS timeline — and one first-party product retrospective (Instagram's year of Edits). No Nielsen Norman Group, UX Collective, Built for Mars, Page Flows or Mobbin teardown of a phone video editor was found; the rest is reviews, an academic student usability test, a desktop design critique and open-source pull requests.

### Cited Findings
- **IMG.LY, "Designing a Timeline for Mobile Video Editing" (20 Aug 2024):** covers collapse/auto-height, ruler labelling, touch-target sizing (≈1 cm² / 44 pt, slightly smaller acceptable for a focused task), handles outside the clip with indents, hit area > 2× visual width, ghost footage outline, snapping to visible targets only with dotted guides and haptics, trim-preview overlay, five-gesture arbitration needing UIKit gesture recognisers under SwiftUI, on-device prototyping because it only "feels right" after iteration. It does not name competitor apps. — [IMG.LY](https://img.ly/blog/designing-a-timeline-for-mobile-video-editing/)
- **Instagram, "One Year of Edits" (22 Apr 2026):** 130+ features in a year with weekly updates; teleprompter and openable templates built from creator feedback; roadmap of pinned favourite tools, customisable tools, speed curves, advanced colour, bilingual captions. — [Edits blog](https://edits.instagram.com/blog/edits-one-year-anniversary/)
- **Adobe's launch posts for Premiere on iPhone (4 and 30 Sept 2025)** exist and describe the multi-track timeline and AI sound effects. (search snippet; not opened) — [Adobe Blog](https://blog.adobe.com/en/publish/2025/09/30/now-available-adobe-premiere-iphone-brings-pro-quality-video-editing-creators)
- **Pratt Institute design critique of CapCut** — but of the **Mac** app (Sept 2025), not the phone app. (search snippet; out of scope) — [Pratt IXD](https://ixd.prattsi.org/2025/09/design-critique-capcut/)
- **Academic usability test of CapCut** (Indonesian, students): UI 2.94, UX 2.90, "good". (search snippet; not opened) — [Universitas Dharmawangsa](https://jurnal.dharmawangsa.ac.id/index.php/device/article/download/9085/pdf)
- **System-design write-up (interview-prep site, not research):** timeline gestures as transactions, proxy previews at 30+ fps, separate thumbnail/waveform caches, export progress + cancel. — [TechInterview](https://www.techinterview.org/post/3233475322/mobile-system-design-video-editor-capcut-imovie/)
- **Adobe's Lightroom mobile gesture reference** — the canonical statement of double-tap-thumb-to-reset and press-and-hold-for-before. — [Adobe Help](https://helpx.adobe.com/lightroom/mobile/get-started/gesture-controls-in-lightroom-for-mobile.html)
- **Apple's iMovie for iPhone guide** — the only vendor manual found that states gestures step by step. — [Apple](https://support.apple.com/guide/imovie-iphone/knae86ec8aec/ios)
- **Open-source mobile editors' pull requests** give concrete handle sizes and snapping rules (24 dp grip in 48 dp target; 16 pt grip; handles active only on the selected clip; catch distance + dead zone). Implementation notes, not research. (search snippets) — [drivelift-android PR](https://github.com/umairgemini1192-netizen/drivelift-android/pull/266); [Montage PR](https://github.com/AtelierSuite/Montage/pull/41); [divine-mobile issue](https://github.com/divinevideo/divine-mobile/issues/10345)

### Inferences
- For the report: IMG.LY's post is the one source whose claims are the result of the authors' own on-device testing of an iOS timeline; its specifics (visible-only snapping, hit area > 2× handle, trim preview, auto-height) can be cited as tested design decisions. Everything about CapCut/InShot/VN is description by tutorial writers and reviewers, not evidence of what works.
- The lack of published teardowns means "what CapCut does" should be presented as convention (what users already know), and the improvements as drawn from IMG.LY, Premiere on iPhone and iMovie, where the sources are concrete.

### Gaps
- No Nielsen Norman Group, UX Collective, Built for Mars, Page Flows or Mobbin material on phone video editors was found in the searches run; Mobbin/Page Flows flows are mostly behind sign-in and were not opened. Absence here means "not found in ~10 searches", not "does not exist".
- No vendor design post from CapCut/ByteDance, InShot, VN or LumaTouch about their interface decisions was found.
- LumaTouch's reference guide, VN's Help Center and Blackmagic's Resolve-for-iPad documentation were not opened; current (2025–2026) LumaFusion-on-iPhone and Resolve-on-iPad interaction details rest on December 2023 reviews.
