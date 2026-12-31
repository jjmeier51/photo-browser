# CapCut mobile (iOS): what it lets a person do — research for Videoza

*Researched 31 Dec 2026 from the web only (CapCut's help centre and resource pages, the App Store listing and
stories, 2025–2026 tutorials). Nobody opened the app for this; where the sources gave nothing, the item says
**(unconfirmed)** and is stated from general familiarity with the app — check it in the app before copying it.*

CapCut on iPhone (version 20.7.1, 24 Dec 2026; iOS 15+; a release nearly every week, every note reading "fixed some
known issues") is a touch timeline editor: one **main track** that never has gaps, any number of **overlay**
(picture-in-picture), text, sticker, effect, filter, adjustment and audio tracks above and below it, a preview on
top, and a scrolling toolbar underneath that changes with what is selected. Nearly every tool is a slider or a grid
of presets with a tick to accept; most can be keyframed, and most have "Apply to all". Its documented ranges are
few: speed 0.1×–100×, curve 0.1×–10×, volume 0–1000 (one guide), export 480p–4K at 24/25/30/50/60 fps.

What changed in 2025–2026 matters for a comparison. The plans were rebuilt (a mobile-only **Standard** tier in
April 2026, **Pro** raised to 1,200 AI credits and 1 TB, an **Ultra** tier in June 2026); features drifted behind
Pro (auto captions carry a Pro badge, camera tracking is Pro, "extract audio" reported Pro by users); CapCut's web
pages say **Retouch and Makeup are "not available now in the United States"** (the US terms name a TikTok USDS
joint venture from 15 Apr 2026; in-app status by region is undocumented); credit-based generative AI works on web
and desktop, not mobile; and CapCut itself says menu names and places move between builds. **CapCut has no
lens-correction / de-fisheye tool** (section 10).

## 1. Timeline basics
- **Split**: select a clip, put the playhead on the cut, tap Split → two independent clips.
- **Trim**: drag a clip's white edge; neighbours on the main track close up (no gaps). The middle is removed by two splits and Delete.
- **Delete**; **Duplicate** (unconfirmed: copy placed right after the clip); **Replace** (swap the media, keep length and edits) and **Reverse** sit at the far right of the clip toolbar.
- **Reorder**: long-press a main-track clip, the track collapses to tiles, drag (unconfirmed gesture).
- **Freeze**: Edit ▸ Freeze inserts a still of the playhead's frame as its own clip; default 3 s on desktop (mobile default unconfirmed), length by dragging its edge.
- **Undo / redo**: two arrows between preview and timeline (unconfirmed position).
- **Tracks**: main track + **Overlay ▸ Add overlay** (move by press-and-hold; an overlay longer than the main track leaves black). A main clip can be sent to an overlay and back (unconfirmed). Higher track draws on top.
- **Zoom** the timeline by pinch; snapping to playhead/clip edges and a main-track magnet exist (behaviour on mobile unconfirmed).
- Transitions are the small square between two main-track clips.

## 2. Speed
- **Normal**: one slider, **0.1×–100×** (three sources), shows the new duration; **Pitch** toggle (speed changes pitch unless told to keep it).
- **Curve**: presets **Montage, Hero, Bullet, Jump Cut, Flash In, Flash Out**, plus **Custom** — a graph of draggable points (add/remove), vertical range **0.1×–10×**. Shapes as another editor copies them: Hero 2×→0.3×→2×; Bullet …→0.3× hold→1.5×; Jump Cut 1×→6× burst→1×; Flash In 5×→1×.
- **Smooth slow-mo**: a tick box on slowed clips that interpolates frames; desktop names the methods **Frame blending** and **Optical flow** (mobile choice of "faster / better quality" unconfirmed).

## 3. Canvas & transform
- **Ratio** ("Format" / "Aspect ratio"): Original, 9:16, 16:9, 1:1, 4:3 confirmed; 3:4, 2:1, 2.35:1, 1.85:1, 5.8″ (unconfirmed).
- **Canvas / Background** (fills what the clip doesn't cover): **Color**, **Image** (stock or own photo), **Blur** (levels of the clip itself, blurred), Brand; "Apply to all".
- **Transform in the preview**: pinch to scale, drag to place, twist to rotate (snaps at 90°, unconfirmed).
- **Edit ▸ Edit**: **Rotate** (90° steps), **Mirror**, **Crop** (free or fixed ratio, with a straighten dial — unconfirmed detail).
- **Opacity** 0–100 and **Blend** modes on overlays (Screen, Multiply, Overlay confirmed; Darken, Lighten, Color burn, Color dodge, Soft light, Hard light, Linear burn unconfirmed).
- **Mask**: Horizontal / Split (line), Mirror, Filmstrip, Circle, Rectangle, Heart, Star (Filmora's and VideoProc's lists); drag to place/size/turn, feather handle, invert (unconfirmed).
- **Chroma key**: colour picker on the preview, then **Intensity** and **Shadow** sliders.
- **Keyframes**: a diamond button beside Play; position, scale, rotation, crop, opacity, volume, filter/adjust values and mask all take keyframes; curves between keyframes ("Graphs").

## 4. Colour
- **Adjust** (per clip, or its own track; "Apply to all"): **Brightness, Contrast, Saturation, Temp, Tint** (several sources), **Exposure, Sharpen, Highlight, Shadow, Brilliance** (CapCut's own pages), **Vibrance, Vignette** (one third-party guide each). Also expected: Fade, Grain, Hue, Clarity, Light sensation, Particles (unconfirmed). Sliders centred at 0, −50…+50; one-way ones 0…100 (unconfirmed for mobile; a desktop reimplementation uses exactly these).
- **HSL**: hue / saturation / lightness per colour band (7–8 bands).
- **Curves** (luma + R/G/B) and **Color wheels**: documented on desktop; mobile unconfirmed.
- **LUTs**: import `.cube` / `.3dl` with an intensity slider — desktop; mobile unconfirmed.
- **Auto adjust** and **Color match** (to a reference frame): one tap + intensity; both Pro.
- **Filters**: categories (Food, Scenery, Retro, Night Scene named; Life, Movies, Portrait, Mono, Style unconfirmed), **intensity 0–100**, "Apply to all clips"; a filter can also be a track segment over several clips.

## 5. Effects, transitions, animations
- **Effects ▸ Video effects**: categories include Light effects, Retro, Nightclub, Star (Trending, Basic, Bling, Lens, Party, Comic, Split unconfirmed). An effect is a **segment on its own track** with start/end; many have an Adjust panel (speed, strength, colour…) and an "Object" choice of what it covers (unconfirmed).
- **Effects ▸ Body effects**: follow a detected person — outlines/glowing lines, auras, clones, muscle, masks, mood, and **Hair Color Change** (then Adjust: colour, texture).
- **Transitions**: categories **Trending, Basic, Camera, Overlay, Light Effect, Split, Distortion, Glitch, Blur, Social Media, Slide, MG, Mask**; names such as Slice Zoom, Burn Split, Zoom Swipe, Paper Burn; **duration slider** (0.1 s up to what the shorter clip allows — unconfirmed bounds; 0.3–1.0 s typical); **Apply to all**; a "none" tile removes it.
- **Animation** (clips and overlays): **In / Out / Combo**, each with a duration slider; Combo runs anywhere in the clip (examples: Funhouse Mirror, Slip and Slide, Smartphone).
- **Text / sticker animation**: **In** (fade, slide, pop, typewriter, bounce), **Out** (fade, blur out, wipe), **Loop** (shake, pulse, wave), with duration.

## 6. Retouch / beauty
*Path: select a clip ▸ **Retouch** ▸ **Face** or **Body**. Mobile's Face panel has four tabs, left to right:
**Retouch, Reshape, Makeup, Manual** (Tuts+). The full lists below are CapCut **desktop 9.9**'s, read from an
open-source re-creation of its panel and cross-checked with a Nov 2026 MiniTool guide; mobile carries the same
families under those tabs but its exact list is unconfirmed. Not offered on CapCut's web tools in the US.*
- **Per person**: faces are found automatically and tracked through the clip; a **Single face** selector edits one person, otherwise all.
- **Auto styles**: one-tap presets (14: Dolly Classic, Cherry Snow, Soda blue, Native, Americano, Highlighter, Soft Glam, Foxy Eyes, Chic Eyes, Gentlemanly, Deep Eyes…).
- **Skin** (0–100): **Clear, Smooth, Whitening** (free); **Clear blemishes, Even, Plump** (Pro); **Smile lines, Dark circles**; **White teeth**; **Skin tone** — 9 swatches + none. Tutorials name these Smooth / Brighten / White teeth.
- **Reshape ▸ Face**: **Small Face, Slim, Width, Jaw, Cheekbones, Shorten, V shape, Chin Length, Lower / Middle / Upper** (thirds of the face), **Hairline**. Two-way sliders −50…+50, one-way 0…100.
- **Reshape ▸ Eyes / Nose / Mouth / Eyebrows**: Eyes — **Size, Bright Eye, Distance, Inner, Position, Slant**; the other three have their own size / width / position sets (names unconfirmed).
- **Makeup**: **Looks** (whole-face presets: Party Tipsy, Peppermint, After School, Killer Smoke…), **Eyelashes, Eye shadow, Eyeliner, Eyebrow, Lipstick, Blush, Trimming** (contour), **Highlights, Freckles, Eye Color**; each a grid of styles with an intensity slider.
- **Manual**: a push brush with **Size** and **Intensity**; restore (unconfirmed).
- **Body ▸ Auto** (found and tracked automatically): **Head, Neck, Arms, Straight shoulders, Wide shoulders, Body** (overall slim), **Waist, Slim legs, Long legs, Chest, Hips, Smooth, Brighten**. Mobile tutorials list Slim, Legs, Waist, Head and Straight shoulders, Wide shoulders, Arms.
- **Body ▸ Manual**: **Stretch** (lengthen between two lines), **Slim**, **Resize**, one slider each.
- **Hair**: Retouch ▸ **Hair** — eight preset colours + **Customize** (a typed colour); or the Body effect above. Per-person / on video unconfirmed.
- **Presets**: Face presets / Body presets, "Save as preset".

## 7. Text
- **Text** menu: **Add text, Text templates, Auto captions, Stickers** (+ Auto lyrics, Draw — unconfirmed). Since 2026 **Captions** may be its own main-toolbar item.
- Editor tabs: keyboard, **Font**, **Style** (colour, stroke, background, shadow, opacity, alignment, spacing, curve), **Effects** (ready-made looks), **Bubble**, **Animation**.
- Text is a track segment: drag edges for time, pinch/drag/twist in the preview; keyframes.
- **Auto captions**: pick the spoken language (or auto) ▸ Generate; **bilingual** via "Translate to"; ~20–30+ languages depending on the page; "Identify filler words" option; tap a caption to edit text, timing, style; batch edit (unconfirmed). Pro-badged in 2026.
- **Text to speech** ("Text to audio"): 100+ voices; AI **Improve / Expand / Shorten** for the wording.
- **Tracking**: place an anchor, tap Tracking, the text follows the object.

## 8. Stickers
- Searchable library by category, emoji and GIF-style animated stickers; a sticker is a track segment with In / Out / Loop animation, keyframes and **Tracking**.
- Own image as a sticker (add from album), cut out with Remove BG; AI sticker generator on web (mobile unconfirmed).

## 9. Audio
- **Audio** menu: **Sounds** (music library by genre, search, favourites, device files), **Sound effects**, **Extract** (audio from another video), **Record** (voiceover, hold or tap), **Text to speech**.
- **Volume 0–1000** per one mobile guide (another says 0–200 %, 100 % = original); keyframeable; **Fade** in / out sliders in seconds, capped by the clip's length.
- **Extract audio** from a selected clip to its own track; mute the clip's own sound; "Reduce original sound" when music is added.
- **Voice effects / voice changer**: presets (Megaphone, Lo-Fi, Myth…) with **Pitch** and **Timbre** sliders.
- **Reduce noise** (toggle), **Enhance voice** (Edit ▸ Enhance voice ▸ Enhance), **Voice isolation / Isolate vocals**, **Loudness normalisation** (desktop "Basic" tab; mobile unconfirmed), speech-triggered ducking.
- **Beats**: **Auto generate** puts yellow dots on the waveform (clips snap to them); beats can be added by hand.
- Audio clips split, trim, duplicate and take **Speed** (with pitch option).

## 10. AI / smart tools
- **Remove BG**: **Auto removal** (person, one tap), **Custom removal** (brush what to keep/remove, then tracked), **Chroma key**; stroke/outline styles for the cut-out (unconfirmed). Free with limits.
- **Auto reframe**: choose a ratio, the subject is kept centred. **Camera tracking** (Pro): follow face, body, hands or a chosen area; "AI movement" adds beat-timed zooms.
- **Stabilize**: **Recommended / Minimum cut / Most stable** (more stable = more crop).
- **Upscaling**: desktop "Enhance quality" **HD / UHD**; mobile **Adjust ▸ Video quality**, also seen as "Enhance quality" with 2K / 4K steps (third-party guides); Pro. Reduce image noise / remove flicker toggles (unconfirmed on mobile).
- **Relight** (unconfirmed on mobile), motion tracking for text/stickers, AI effects, **AutoCut** (home screen: clips → finished video), **Long video to shorts**, **Script to video** (credit-based, mainly web/desktop), **Templates** tab (replace the placeholders).
- **Lens correction / de-fisheye: not there.** CapCut's own page on lens distortion names no such control and falls back on a prompt-based image tool; its "fisheye" items *add* distortion. People correct action-camera footage elsewhere — the camera's Linear mode, Filmora's Lens Correction (camera profile + slider), VideoProc, DaVinci Resolve / Premiere, FFmpeg `lenscorrection` (k1, k2) — or crop in. **This would be a Videoza feature CapCut lacks.**

## 11. Cover
- A **Cover** button at the left end of the main track (position unconfirmed) opens a cover editor: **pick a frame** by scrubbing, or **upload an image** from the album.
- On top of it: text, cover **templates**, shapes, stickers, frames, filters; **Save**.
- The cover is the project's thumbnail and the cover used when posting; whether it is embedded in the exported file is unconfirmed.

## 12. Export
- Tap the resolution label beside **Export** (top right): **Resolution** 480p / 720p / 1080p / 2K / 4K (2K/4K only if the device and the source allow — iPhone 8 and later; a template can lock 1080p); **Frame rate** 24 / 25 / 30 / 50 / 60; **Code rate** — named levels, not a number (Low / **Recommended** / High); **Smart HDR** toggle, shown only with HDR sources on capable iPhones (iPhone 12+), needs HEVC to keep HDR.
- **Codec** H.264 by default, HEVC as the smaller / HDR choice (mobile picker reported by third parties; unconfirmed officially). **Format** MP4 (MOV choice unconfirmed); **GIF** export (unconfirmed on mobile). An **estimated file size** is shown under the sliders (unconfirmed).
- Free vs paid: the App Store promises "up to 4K at 60 fps with no watermarks" to subscribers; CapCut's help says 4K / 60 fps / No watermark are locked for non-Pro, while a 2026 free-account test could still pick 1080p / 60. Free mobile exports over **15 minutes** (varies by region) or using any Pro-badged item prompt for Pro; declining still exports, with a watermark.
- **Ending clip**: a branded outro is appended to the timeline by default — select it and Delete, or turn off "Add default ending" in settings (toggle name from one unofficial source).
- Saves to the Photos library; then a share sheet: TikTok first, also Instagram, YouTube, WhatsApp, Facebook, Other.

## 13. Project management
- Home screen: **New project**, tool tiles (AutoCut, templates, AI tools), and **Projects** (drafts) saved automatically.
- Per project (⋯ or long-press): **Rename, Duplicate, Delete** (mobile rename/duplicate unconfirmed; deletion is permanent), upload to **Space** (cloud) to open on desktop/web with the same account. Free cloud ended Aug 2024; Pro has 1 TB.
- **Templates** tab; a finished draft can be kept as a reusable template.

## 14. UI structure
- **Screen**: top bar (✕, help, resolution label, **Export**); **preview**; a row with time, **Play**, **keyframe** diamond, undo / redo, full screen; **timeline** (Cover + mute at the left of the main track, **+** at its right, playhead fixed in the middle); **bottom toolbar** (scrolls sideways; a « at its left goes back a level).
- **Main toolbar, nothing selected** — best-established order (no source gives it whole; unconfirmed): **Edit · Audio · Text · Stickers · Overlay · Effects · Filters · Ratio (Format) · Canvas (Background) · Adjust**. 2026 builds add **Captions** as its own item.
- **Clip selected ("Edit")** — assembled from partial orders (unconfirmed as a whole): **Split · Speed · Volume · Animation · Delete · Enhance voice · Remove BG · Retouch · Edit (Rotate / Mirror / Crop) · Mask · Chroma key · Overlay ⇄ Main track · Extract audio · Filters · Adjust · Opacity / Blend · Voice effects · Stabilize · Auto reframe · Camera tracking · Reduce noise · Duplicate · Freeze · Reverse · Replace**. Known for certain: Split first; Mirror between Extract audio and Filters; Reverse and Replace last.
- Text / sticker / audio selected: their own strips (Split, Copy, Style or Volume, Animation or Fade, Tracking, Text to speech, Delete…).

## Sources
- CapCut help — How do I export 2K/4K videos: https://www.capcut.com/help/export-videos-in-capcut
- CapCut help — Why is there no 2K/4K export option: https://www.capcut.com/help/no-2k-or-4k-option-for-export
- CapCut help — Why am I prompted to join CapCut Pro when exporting: https://www.capcut.com/help/join-capcut-pro-for-exporting
- CapCut help — Export a video without a watermark: https://www.capcut.com/help/how-to-export-video-without-watermark
- CapCut help — How do I recognise subtitles: https://www.capcut.com/help/how-to-recognise-subtitles
- CapCut help — Bilingual subtitles: https://www.capcut.com/help/bilingual-subtitles
- CapCut — Standard vs Pro: https://capcut.com/resource/capcut-standard-vs-pro
- CapCut — Face retouching (US notice): https://www.capcut.com/tools/face-retouching
- CapCut — How to slim a body picture: https://www.capcut.com/resource/how-to-slim-body-in-a-picture
- CapCut — Change hair colour (Retouch ▸ Hair): https://www.capcut.com/resource/change-hair-color-photoshop
- CapCut — Speed up a video on iPhone: https://www.capcut.com/resource/speed-up-a-video-on-iphone
- CapCut — Speed curve: https://capcut.com/tools/speed-ramp
- CapCut — Smooth slow motion: https://www.capcut.com/resource/how-to-make-a-smooth-slow-motion-video-in-capcut
- CapCut — Free video transitions: https://capcut.com/tools/free-video-transitions
- CapCut — Stabilizer: https://www.capcut.com/resource/capcut-stabilizer
- CapCut — How to upscale video: https://www.capcut.com/resource/how-to-upscale-video
- CapCut — Lens distortions: https://www.capcut.com/resource/lens-distortions
- CapCut — Change the thumbnail of a YouTube Short (Cover): https://www.capcut.com/resource/how-to-change-thumbnail-of-youtube-short
- CapCut — TikTok thumbnails (Cover): https://www.capcut.com/resource/tiktok-thumbnails
- App Store — CapCut listing: https://apps.apple.com/gb/app/id1500855883
- App Store story — 5 tips for AI-powered CapCut edits: https://apps.apple.com/us/story/id1745127492
- App Store story — CapCut templates, animation, overlay, filters, beats: https://apps.apple.com/qa/ipad/story/id1705686145
- VideoProc — How to use CapCut: https://www.videoproc.com/video-editor/how-to-use-capcut.htm
- Hollyland — CapCut video editing guide (Jun 2026): https://www.hollyland.com/blog/topics/capcut-video-editing
- Hollyland — CapCut HDR video export: https://www.hollyland.com/blog/topics/capcut-hdr-video-how-to-export-and-create-an-hdr-look
- Hollyland — Adjust volume in CapCut mobile: https://www.hollyland.com/blog/topics/adjust-volume-in-capcut-mobile
- Cursa — Exporting from CapCut: https://cursa.app/en/page/exporting-from-capcut-desktop-mobile-aspect-ratios-quality-settings-and-platform-ready-files
- Cursa — CapCut workspace: https://cursa.app/en/page/capcut-desktop-mobile-workspace-projects-media-and-cross-device-setup
- Shinel Studios — CapCut mobile export settings: https://shinelstudios.in/export-settings/capcut-mobile/youtube
- Asendify — Colour grade in CapCut mobile: https://www.asendify.co/blog/how-to-color-grade-in-capcut-mobile/
- Filmora — Colour grade in CapCut: https://filmora.wondershare.com/advanced-video-editing/how-to-color-grade-video-in-capcut.html
- Filmora — CapCut mask: https://filmora.wondershare.com/video-editing/capcut-mask.html
- Filmora — Lens correction: https://filmora.wondershare.com/guide/lens-correction.html
- Edit at Ease — Remove background in CapCut (2026): https://editatease.com/blogs/how-to-remove-background-in-capcut
- capcutguide.com — CapCut effects: https://capcutguide.com/capcut-effects/
- Alphr — Change hair colour in CapCut: https://www.alphr.com/capcut-change-hair-color/
- MiniTool — Retouch your face in CapCut: https://moviemaker.minitool.com/news/retouch-your-face-in-capcut.html
- MiniTool — Edit body shape in video (Nov 2026): https://moviemaker.minitool.com/news/how-to-edit-body-shape-in-video.html
- Tuts+ — How to retouch faces in CapCut (search excerpt; page refused): https://photography.tutsplus.com/tutorials/how-to-retouch-faces-in-capcut-the-complete-guide--cms-108852
- Tuts+ — A complete guide to body effects in CapCut (search excerpt; page refused): https://photography.tutsplus.com/tutorials/a-complete-guide-to-body-effects-in-capcut--cms-108858
- GitHub — re-creation of CapCut 9.9's Retouch ▸ Face panel (third party): https://github.com/doaibu0000000/AlurStudio/pull/269
- GitHub — re-creation of CapCut 9.9's Retouch ▸ Body panel (third party): https://github.com/doaibu0000000/AlurStudio/pull/270
- Vanity Filter — Smooth skin in CapCut and the US Retouch catch (Oct 2026): https://www.vanityfilter.com/articles/smooth-skin-in-capcut
- Sonary — CapCut's Retouch tool removed for US users (Jun 2026): https://sonary.com/content/capcuts-retouch-tool-removed-for-u-s-users-what-happened-whats-affected-and-the-best-alternatives
- BIGVU — CapCut free vs Pro, the 2026 restructure: https://bigvu.tv/blog/capcut-free-vs-pro-what-2026s-restructure-actually-gives-you/
- Pixflow — CapCut 2026 updates: https://pixflow.net/blog/capcut-2026-update/
- ChatCut — speed-ramp presets (shapes): https://chatcut.io/blog/how-to-speed-ramp-a-video
- CapCut — AutoCut on the mobile app (search excerpt): https://www.capcut.com/resource/autocut-for-videos
- CapCut — How to use freeze frames (search excerpt): https://www.capcut.com/resource/how-to-use-freeze-frames
- CapCut help — Delete a history task / project (search excerpt): https://www.capcut.com/help/delete-history-task
- Tuts+ — Custom backgrounds in CapCut (search excerpt): https://photography.tutsplus.com/tutorials/how-to-create-custom-backgrounds-in-capcut--cms-108866
