# What Photo Browser for Mac could borrow from Spotify and Apple Wallet (research, Dec 8, 2026)

A research note, not a spec: what Spotify's desktop app and Apple Wallet do well, why it works, and where each
idea would fit in Photo Browser for Mac. **Built since: A (the folder header, feature-notes §6bz) and G (the browse
page, §6ca)** — each behind a View menu switch and in a commit of its own. Each idea names the files it would touch
and a rough size: **S** = an afternoon, **M** = a day or two, **L** = several days.

Sources are at the end. Some of what follows comes from third-party design write-ups and Spotify's community
forum rather than official documentation; that's flagged where it matters.

---

## 1. What makes each one work

### Spotify (desktop)
- **Colour taken from the artwork.** The page around an album or playlist is tinted with a colour drawn from
  its cover. A third-party design study describes the pipeline as dominant colour → vibrancy filter → contrast
  check → gradient. A colour too dark for the near-black canvas is brightened, and when no colour can be
  extracted the page falls back to plain black. Every page feels like its content without a theme per page.
- **A dark, quiet canvas with one accent.** Near-black (#121212) behind everything, and one green used only for
  the things you act on: play buttons, active states, calls to action.
- **"Your Library" as a sidebar with filter chips.** Chips at the top (Playlists, Artists, Albums, Podcasts),
  combinable with By you / Downloaded. With none chosen, everything is mixed together. Sort by Recents,
  Recently Added, Alphabetical, Creator or Custom Order. **The chosen filter and sort are remembered across
  restarts**, and on mobile each filter keeps its own sort.
- **Pinned items** at the top of the library. Users repeatedly complain about the four-item cap.
- **Three densities**: Compact (text only), List, and Grid (large covers), plus Date Added / Last Played
  columns in the list views.
- **Resizable side panels**: the library on the left and the Now Playing view on the right each take more or
  less room by dragging. Forum users dislike how cramped this gets in a half-width window, where the library
  shrinks to bare icons.
- **The persistent bottom bar**: whatever is playing stays in one place on every page, with the queue one click
  away.

### Apple Wallet
- **The stack.** Cards overlap vertically, so only each card's top edge shows. The card lower on screen sits on
  top. Selecting one lifts it out and the others slide away. The motion copies a physical stack, so you know
  how to use it before reading anything.
- **A card is the thing itself**: colour and artwork identify it at a glance, with the few fields that matter
  on its face. Apple's own guidance is to keep a pass clean and simple, fitting Wallet, rather than copying a
  physical card.
- **Activity under the card.** A payment card shows its latest transaction on its face and the full list under
  a tab. Each line is short: who, when, how much.
- **Details on the back.** Everything secondary is one tap away: the ⓘ / "flip" to the pass's back.
- **Physical feedback**: a bounce at the end of a scroll, springy reordering.
- **Lessons from its critics.** Design critiques note that hidden gestures (reorder, the back of a pass) are
  hard for people who don't already know Apple's gesture vocabulary, and suggest a visible info button. Google's
  copy of the vertical stack was criticised because two cards from one bank look alike once names are hidden.
  A card needs a distinct picture *and* a name.

---

## 2. Ideas for Photo Browser for Mac, ranked

### A. Colour from the cover — a folder page header (Spotify) · **M** · top pick
Opening a folder shows a header band: the folder's cover large on the left; its name, counts ("1,204 photos ·
86 videos · 2019–2026") and birthday/age; and a gradient drawn from the cover's own colour fading into the grid
below. One accent-coloured round **Play** button starts a slideshow. **Shuffle** starts Randomized Clean Up or a
shuffled slideshow.
- Why it fits: folder covers already exist on both apps (`folder_covers.py`, GIF covers). The app already keeps
  text above contrast floors (`themes.derive`), which is exactly Spotify's "contrast check" step.
- How: dominant colour from the cover thumbnail (a coarse histogram or k-means on a 64 px copy, no new
  dependency). Raise its lightness until text on it passes `derive`'s floor, falling back to the theme's
  background when no colour comes out. Draw it in a `QWidget` above `Pane`'s view. It collapses to a slim bar
  on scroll, like Spotify's sticky title. Respect Reduce Motion (`reduce_motion()`).
- Files: `photo_browser.py` (`Pane` header), `themes.py` (colour + contrast), `folder_covers.py`.

### B. Library sidebar: pins, chips, remembered sort, density (Spotify) · **M**
Turn the sidebar into a "Your Library":
- **Pinned folders** at the top, with no four-item cap (the most-complained-about limit), and drag to reorder.
- **Filter chips**: Folders · Favorites · Tagged · People · Places · Downloads (profile folders, from their
  records). Chips combine, and with none chosen everything shows.
- **Sort**: Recents (folders you opened, from `recent_folders`), Recently Added, A–Z, Most Photos, Custom.
  **Each chip remembers its own sort**, and the choice survives restarts (`app_identity.settings()`).
- **Density**: Compact (names only), List (small cover + counts), Grid (covers).
- Files: the sidebar code in `photo_browser.py`, `highlights.py` (pins are close to highlight folders),
  `menubar.py` (every command still in the menu bar).

### C. One activity bar at the bottom (Spotify's player bar) · **M**
Downloads, upscales, AI jobs, Smart Merge, Export All Frames and Cache Thumbnails each have their own window
today. A slim bar along the bottom of the main window would show the job in progress (name, small thumbnail,
progress, Stop). A **Queue** popover would list the rest, finished ones included, each with "Show" and "Undo"
where it applies. The windows remain for detail.
- Why: the Mac app runs many long jobs, and the person shouldn't hunt for the window that's working.
  `MainWindow.busy_windows` already knows which windows are working.
- Files: `photo_browser.py` (`MainWindow`), a small `activity_bar.py`; each job window reports through one
  signal.

### D. Downloads as a Wallet of cards · **M** · top pick
**Go ▸ Downloads** shows every profile folder as a card: Instagram, TikTok, Facebook, SimpCity, Threads,
Depop, Fanfix, Nebraska Volleyball and taylorpictures.net, each found from its record file. Cards are stacked
Wallet-style, showing each card's top edge with the person's cover and the site's colour. Clicking one lifts it
out:
- **Face**: cover, name, site, total files, and the last run ("Dec 5 · 42 new").
- **Activity**: earlier runs as short lines, like Wallet's transactions ("Nov 28 · 3 new · 1 failed").
- **Get New** as the one primary button.
- **The back** (a visible ⓘ button, never a hidden gesture, per the critiques) shows Folder Info's links, the
  birthday, the tags and the record's details.
- Why: the downloaders' state is scattered over right-click menus today, and the records hold everything a card
  needs (`.instagram.json` and the rest, `folder_info.py`). A distinct cover *and* a name on every card avoids
  Google's "two cards look alike" problem.
- Files: a new `downloads_wallet.py` window (painted with `QPainter`, spring motion via
  `QPropertyAnimation` / `QEasingCurve.OutBack`), reading the records through `net_fetch.load_json`. It needs a
  per-run history appended by each downloader (one line per run in the record), which they don't keep today.

### E. Drives as Wallet cards (Wallet) · **S**
**Go ▸ Drives**: each connected drive as a card. The face shows the name, a ring for space used, and the last
**Check Files** / clone date. The back shows file system, checksums recorded and folders. One primary action:
**Open**.
- Files: `photo_browser.py` (`external_volumes`), `clone_drive.py` for last-check dates.

### F. A right-hand Info panel that stays open (Spotify's Now Playing view) · **M**
Get Info as a resizable right-hand panel that follows the selection. It would show a large preview, then
date/place/camera, tags (editable), the AI prompt, likes and reaction score, and age. Today it's a separate
window or the viewer's Info. Spotify's forum shows the risk is crowding, so it should hide itself below a window
width and be toggled with ⌥⌘I.
- Files: `photo_browser.py`, reusing `media_info.image_info` / `video_info`.

### G. Search that suggests before you type (Spotify's Search page) · **S**
An empty search shows **Recent searches** (the app already notes searches — `_note_search`) and **Browse
tiles**: big colourful tiles for Media Types (Selfies, Slo-Mo, Screenshots…), Years, Places, People and Tags.
Each tile runs the search it stands for (`is:selfie`, `year:2024`, `tag:…`). The colour of each tile comes from
idea A's cover colour.
- Files: `photo_browser.py` (search page), `search_query.py` (unchanged — the tiles just type queries).

### H. "Your Year on the Drive" (Spotify Wrapped) · **M**
In December, a slideshow-style summary of the year: photos and videos added, top folders, top places
(`places.py`), the most-favorited, the people seen most (`people.py` — Mac only, as now), the busiest day, and
the year's best-rated AI results. It ends with a collage (`collage.py`) to save. It's all read from data the app
already keeps; nothing new leaves the Mac.

### I. Feel: motion and feedback (both) · **S**
- Spring easing on cards and panels (`QEasingCurve.OutBack`, short: 180–250 ms), a little overshoot at the end
  of the grid, and a hover play button on video tiles (Spotify's hover-to-reveal play).
- Placeholders that match the layout while loading (already started: `draw_placeholder`, §6bj).
- All of it off with Reduce Motion, as now.

---

## 3. What not to copy

- **Spotify's black-only canvas.** Photo Browser for Mac has 70 looks and seasonal themes; idea A's colour
  should work *within* the chosen theme, not replace it.
- **Caps on pins** (Spotify's four) and anything else that forces the person to choose what they keep close.
- **Gesture-only controls.** Wallet's critics are right that hidden gestures go unfound. Every new action stays
  a visible button **and** a menu-bar command (the app's rule: `act(...)`, Find a Command…).
- **Cramped side panels in a small window.** Panels hide themselves under a width rather than squeezing the grid
  to icons.
- **Cards that look alike.** Every card needs its own picture and its name.

---

## 4. Suggested order

1. **A — the folder header with cover colour.** Seen on every folder; builds the colour step the others reuse.
2. **D — Downloads as Wallet cards.** Brings scattered downloader state into one place. Needs per-run history in
   the records first.
3. **G — Browse tiles in search.** Small, and makes Media Types, Places and People discoverable.
4. Then **C** (activity bar), **B** (library sidebar), **F** (Info panel), **E**, **H**, **I** as time allows.

---

## Sources
- [Spotify: Color, emotion and design at scale — third-party design study (blakecrosley.com)](https://blakecrosley.com/guides/design/spotify)
- [How does Spotify's lyrics color selection work? (UX Planet)](https://uxplanet.org/how-does-spotifys-lyrics-color-selection-work-67d4fc8805dc)
- [Spotify Colors: 5 ways Spotify uses colors (Eggradients)](https://eggradients.com/blog/spotify-colors)
- [Inside the redesign: why Spotify went black (Fast Company)](https://www.fastcompany.com/3028603/inside-the-redesign-why-spotify-went-black)
- [Spotify design & branding guidelines](https://developer.spotify.com/design/)
- [Spotify newsroom: a new "Your Library" (2021)](https://newsroom.spotify.com/2021-04-29/listeners-can-explore-their-spotify-collections-faster-and-easier-with-a-new-your-library-2/)
- [MacRumors: Spotify's updated Your Library with grid views and dynamic filters](https://www.macrumors.com/2021/04/29/spotify-updated-your-library-filters-grid-view/)
- [Spotify Community: Desktop — new Your Library sidebar](https://community.spotify.com/t5/Your-Library/Desktop-New-Your-Library-sidebar/m-p/5574376/highlight/true)
- [Spotify Community: New Your Library view (iOS & Android)](https://community.spotify.com/t5/Your-Library/New-Your-Library-view-iOS-amp-Android/m-p/5196163)
- [Design critique: Apple Wallet (iOS), Pratt IXD, 2026](https://ixd.prattsi.org/2026/09/design-critique-apple-wallet-ios/)
- [Design critique: Apple Wallet (iOS app), Pratt IXD, 2021](https://ixd.prattsi.org/2021/09/design-critique-apple-wallet-ios-app/)
- [Apple Human Interface Guidelines: Wallet](https://developer.apple.com/design/human-interface-guidelines/wallet.md)
- [Apple Wallet animation in React Native (Level Up Coding)](https://levelup.gitconnected.com/apple-wallet-animation-in-react-native-2faaf4dd10a4)
- [Hacker News discussion of the Wallet stack](https://hn.svelte.dev/item/48021561)
- [Google Wallet's card-stack redesign and the look-alike cards problem (Android Gadget Hacks)](https://android.gadgethacks.com/news/google-wallet-card-stack-design-problem-cards-look-alike/)
- [9to5Google: Google Wallet card stack redesign](https://9to5google.com/2026/10/06/google-wallet-card-stack-redesign/)
- [Apple Support: Wallet stack](https://discussions.apple.com/thread/253825499?page=1)
- [Apple Support: transaction history in Wallet](https://discussions.apple.com/thread/8167466)
