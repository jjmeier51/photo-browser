# Audit of the app's existing offline-folder sync (code read, Dec 30 2026)

Source: the app's own `LocalSync.swift` (engine + Library side) and `LocalSyncView.swift` (screens), read in full by the coordinator. These are findings about the code as it stood before this work, for the report to set the research against. Facts here are from reading and, where marked **[run]**, from compiling the engine with a Swift 6.2 toolchain on Linux and running it against real folders.

## How it worked

- A folder of the external SSD can be "kept on the iPhone": a copy under `Documents/Local Folders/<same relative path>`. Per pair the app keeps `manifest.json` (every file's size + modified time when the two sides last agreed) and two metadata base snapshots. A change is "differs from the manifest on that side" (a three-way design: base, iPhone, drive).
- Two commands: **Retrieve from Local Folder** (iPhone → drive only) and **Sync to Local Folder** (Retrieve first, then make the iPhone match the drive). A toolbar ⟳ button and "Sync All Now" existed; an "Also Sync by Itself" switch (off by default) could run it automatically.
- Anything leaving the drive goes to the drive's Recently Deleted, and only after a review sheet listing each item with its reason, each with a tick (the owner's standing rule).
- Moves were detected by (size, modified time, name) and done as moves. Conflicts (changed on both sides) kept both, the iPhone's renamed "name (local copy)". Tags / favourites / captions were merged three-way as JSON.

## Defects found

1. **The scan could come back empty on an iPhone — the cause of "0 KB" folders, and worse.** `scan()` walked with `FileManager.enumerator(at:)` and kept an item only if its path string began with the folder's path string. On iOS the app container is spelled both `/var/mobile/…` and `/private/var/mobile/…`; when the enumerator's items and the folder URL are spelled differently, no item passes and the scan of a full local copy returns nothing. Consequences, all following from the code: (a) an empty local scan is treated as "a pair never synced", so the manifest is ignored; (b) the plan becomes "copy every file from the drive again"; (c) every copy is refused because the file is already there; (d) the pair's stored size is recomputed from the (empty) list → **0 files, 0 KB shown for a folder that is full**; (e) the manifest is rewritten empty; (f) nothing changed on the iPhone ever reaches the drive. So from the second sync on, the feature did not sync. The size shown in the Local Folders list was this stored number, never a measurement.
2. **Not symmetric — not a true two-way sync.** A file edited on the iPhone but deleted on the drive was deleted on the iPhone too ("the drive decides"), while the mirror case (deleted on the iPhone, edited on the drive) kept the edit. A failed replace on the drive could therefore turn into loss of the iPhone's edit on the next run (the drive's old version is already in Recently Deleted, the new one didn't arrive, the next run sees "deleted on the drive").
3. **Removals from the iPhone were never shown.** Files the drive no longer had were moved to the iPhone's Recently Deleted with only a count in the summary; an older local version replaced by the drive's newer one was erased outright (`removeItem`).
4. **No guard against a side that comes up empty.** A drive folder that mounted without its files (or was emptied by mistake) would plan the removal of the whole local copy.
5. **A drive unplugged mid-run read as success.** After asking for items to be moved to the drive's Recently Deleted, the code checked `fileExists` to see they were gone — on a disconnected drive everything reads as gone, so deletions were recorded as done.
6. **A folder renamed on the iPhone left an empty folder on the drive that had to go through the review** (each file was moved individually; the emptied folder was "something leaving the drive").
7. **Identical files with different timestamps were treated as conflicts** (no content check), so a lost or damaged manifest produced "(local copy)" duplicates.
8. **Copies were not verified** and creation dates were only re-set when the modified time had drifted.
9. **Accented names: the wrong bytes could be handed to the file system.** (Corrected after running it.) Swift treats "é" stored precomposed (NFC) or decomposed (NFD) as the same String, so the two sides' tables always matched. But the path used for a file operation carried whichever side's spelling happened to be in hand. On a volume that tells the two spellings apart (exFAT may; APFS does not) a file could be looked for under a spelling it isn't stored under, and a new file could land in a second folder beside the first.
10. Two verbs (Sync / Retrieve), a confirmation alert even for runs that remove nothing, and an automatic mode the owner does not want.

## What was changed in this work (so the report can say what the research led to)

- Scan rebuilt to build each relative path from the names walked through (cannot be affected by how the container is spelled); paths are kept precomposed with each side's own stored spelling beside them, and every file operation uses the side's own spelling. A name new on the iPhone that the drive already has in other capitals is set aside and reported instead of failing at every sync. Folder size is now measured from the files (`totalFileAllocatedSize`), with "unknown" distinct from 0.
- One reconciliation table applied the same both ways; a deletion only travels to a file the other side left exactly as it was; delete-vs-edit keeps the edit; both-changed keeps both; identical bytes under different times are recognised (read and compared) and only re-timed.
- Whole-folder renames detected and done as one rename on the other side.
- Removals from either side are listed with reasons before anything goes, and go only to that side's Recently Deleted; replaced versions too. If more than half the agreed files would leave one side, the review says so first and starts with nothing ticked.
- The drive is re-checked before anything is taken as "gone"; a drive lost mid-run ends the run without recording anything as agreed.
- Copies verified by size; modified and creation dates set explicitly.
- The engine's file work was separated from the app (`execute` with a few hooks) so it could be run: **[run]** 52 scripted checks on real folders pass, including 240 rounds of random adds / edits / deletes / moves / folder renames on both sides — every round ended with both sides identical, nothing left to do, no failed step, and nothing added or edited lost.
- UI: one verb, **Sync Now**, per kept folder, shown when the drive is connected; never automatic; no question when nothing would be removed.
- Not verified: anything on a real iPhone (the Swift cannot be built here; the UI and the app-side glue are type-checked against stand-ins only).
