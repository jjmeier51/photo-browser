# Two-way (bidirectional) folder sync: algorithms and safety rules of established synchronizers

Scope: local / removable-drive two-way sync with a remembered "last agreed" state (base snapshot + two sides), as
documented for Unison, rclone bisync, Syncthing, FreeFileSync, Dropbox (Nucleus), Nextcloud/ownCloud, Resilio,
git-annex and rsync. Researched Dec 30, 2026.

Reading note on source quality: the tool docs were read through a page-summarising fetcher, so wording marked with
quotation marks is what that fetcher returned as verbatim; option names, defaults and file-name patterns were asked for
explicitly. The Unison specification paper (Pierce & Vouillon) was read directly as text. Where only a search snippet
or a forum post was available it is said so. Everything under "Inferences" is my own reasoning, not a source's.

---

## 1. How each tool detects changes since the last sync, and what it stores per file

### Takeaway
Every state-based synchronizer keeps an archive of the last synchronized state and defines a "change" as "differs from
the archive" — never "differs from the other side". Cheap detection is (size + mtime [+ inode / file id]) against the
archive, with a content fingerprint only for files whose cheap attributes moved; the archive is the only thing that can
tell "created here" from "deleted there".

### Cited Findings
- Why a base is needed at all: with only the two current replicas "there is no way for it to tell … whether a new file f … has been created in replica a or an existing file f has been deleted from replica b"; "all state-based synchronizers store some kind of archive between synchronizations, describing the last synchronized state of the replicas". — [Pierce & Vouillon, "What's in Unison?"](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Definition of a change: "a path p has changed in a replica a (compared to an archive o) if ¬(a@p ∼ o@p)" — compared with the archive, per replica. — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- User-level synchronizers cannot rely on an OS change log: "It is not generally possible (at least, in any portable fashion) for user programs to get access to a log or trace of updates to the filesystem. Hence … the only information it has available is the current contents of the replicas, plus whatever information it may have saved at the end of its last run." — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Unison's archive does not hold file contents: "the real implementation stores just a fingerprint of each file's contents … we can do this by keeping cryptographic fingerprints of the contents of each file". — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Unison manual: "a path is *updated* (in some replica) if its current contents are different from its contents the last time it was successfully synchronized." Modification time alone is not an update (a touched file with unchanged contents is not an update). Each replica has its own archive; contents recorded per path are: file bytes (as fingerprint) + permission bits; symlink target; "DIRECTORY" + permissions; or "ABSENT". — [Unison manual 2.54](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Unison fast detection: on Unix, update detection uses inode number and modtime rather than reading contents; if neither changed, the file is treated as unchanged; detection may give "false updates" but "will never miss a real one" in normal circumstances. `fastcheck` (true/false/default): default is fast checks on Unix replicas and slow (full content) checks on Windows replicas; with fastcheck on Windows it uses file creation times as "pseudo inode numbers" (another passage: modification time and length as the "pseudo inode number") and "this may cause Unison to miss propagating an update" if mtime and length are both unchanged — though it "will not overwrite such an update". `ignoreinodenumbers`: "makes Unison not take advantage of inode numbers during fast update detection"; the `fat` preference turns it on (see §8). — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- rclone bisync: "bisync retains the listings of the `Path1` and `Path2` filesystems from the prior run" (one listing per side, files named `…path1.lst` / `…path2.lst` in `~/.cache/rclone/bisync`), makes a fresh listing of each side, and classifies each file per side as New, Newer, Older or Deleted relative to that side's prior listing. "By default, bisync compares files by modification time and size"; `--compare` takes any of `size`, `modtime`, `checksum`, and with `checksum` the hashes are stored in the listing files. — [rclone bisync docs](https://rclone.org/bisync/)
- rclone bisync caveat on its default: content changes without an mtime or size change are not detected by default. — [rclone bisync docs](https://rclone.org/bisync/)
- Syncthing: on a scan "the existing files are checked for changes to their modification time, size or permission bits"; any change triggers a rehash into a block list (blocks 128 KiB–16 MiB, SHA-256 per block). Changes are found by a filesystem watcher (default on, batches for 10 s, deletes delayed a further 1 min) plus a full scan hourly by default. — [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html)
- FreeFileSync two-way: after the first sync it creates a database file (`sync.ffs_db`) in each base folder and uses it to "compare the current file system state against the last synchronization" to decide directions; "changes (creates, updates, and deletes) … flow in both directions". — [FreeFileSync manual: Synchronization Settings](https://freefilesync.org/manual.php?topic=synchronization-settings)
- FreeFileSync comparison variants: "File time and size" ("considers two files equal when both modification time and file size match"), "File content" (slowest; suggested when modification times are unreliable), "File size". — [FreeFileSync manual: Comparison Settings](https://freefilesync.org/manual.php?topic=comparison-settings)
- Dropbox Nucleus persists three trees: Remote Tree (latest cloud state), Local Tree (last observed on-disk state), Synced Tree (last known fully synced state). The Synced Tree is the merge base: if the Local Tree matches the Synced Tree for a path that exists remotely, the file was added remotely, not deleted locally — "without the Synced Tree, those two cases look identical". It stores observations and derives the work from the trees, rather than storing pending actions per file as the old engine did; sync is complete when all three trees match. Nodes are keyed by a unique id, not path. — [Dropbox: Testing sync at Dropbox](https://dropbox.tech/infrastructure/-testing-our-new-sync-engine)
- Nextcloud desktop: conflicts are defined against the last sync — a conflict is when "a file has changed on the local side and on the remote between synchronization runs". — [Nextcloud user manual: conflicts](https://docs.nextcloud.com/server/stable/user_manual/en/desktop/conflicts.html)
- rsync (one-way, for comparison): default "quick check" "looks for files that have changed in size or in last-modified time". — [rsync(1)](https://download.samba.org/pub/rsync/rsync.1)

### Inferences
- Per-file record that covers every tool's needs: relative path (in one canonical spelling, see §10), kind (file/dir), size, mtime (at the precision the *coarser* filesystem can hold), a stable file id where the filesystem has one (inode / file id), and an optional content fingerprint filled lazily. Unison and bisync both keep **one archive per replica** (what that side looked like when both agreed), which is what lets each side be compared in its own filesystem's terms (its own mtime precision, its own name spelling).
- For a library of large media files that are almost never edited in place, size + mtime against the base is the right primary detector (it is every tool's default), with hashing reserved for the cases in §8.
- A change journal (FSEvents-style) is an optimisation only; all of these tools remain correct from "current listing vs. archive" alone, which matters for a removable drive that is changed by other programs while unplugged.

### Gaps
- The exact per-line content of an rclone bisync listing file (flags, size, hash, id, modtime, name) is not described on the doc page sections read; not confirmed here.
- The contents of the Nextcloud/ownCloud local sync journal (etag, mtime, size, inode, file id) could not be fetched (the architecture page returned 404); an old architecture page seen only as a search snippet mentions the journal and an ignored pattern `*_conflict-*`. Not confirmed.
- Resilio's change detection is not publicly specified; only help-desk and forum material was found.

---

## 2. The reconciliation table for (base, side A, side B)

### Takeaway
The formal rule is three laws — never overwrite a user's change, never invent content, stop at conflicts — plus
"propagate everything else" (maximality). A path is a conflict exactly when both sides differ from the base *and* from
each other; identical changes on both sides are silently recorded as agreed. Tools differ on delete-vs-modify (Unison:
conflict; rclone bisync: the modified file survives; Syncthing: conflict copy kept if the delete wins).

### Cited Findings
- Law 1 (preserve user changes): "it must never overwrite a change made by the user" — `¬(o ∼ a) ⟹ a′ ∼ a`. Law 2 (propagate only user changes): "it must never 'make anything up'" — if the synchronizer changes a path on one side, the new value must be the other side's value. Law 3 (stop at conflicts): `conflict(o,a,b) ⟹ (a′ = a) ∧ (b′ = b)`. — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Conflict definition: "We say that o, a, and b conflict … if ¬(a ∼ b) ∧ ¬(o = a) ∧ ¬(o = b)" — the two sides differ at this node, and each differs from the base somewhere in its subtree. — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Named conflict cases in the paper: "changing a file node in two different ways", "deleting a file in one replica and changing its contents in the other", "creating the same new file with different contents". — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Directory deleted on one side while a file inside was changed on the other: "Unison adopts a conservative approach, defining this case as a conflict and refusing to take any action without explicit instructions from the user." The conflict is at the directory: "the synchronizer is not allowed to change either replica anywhere below p" — it must not, for instance, go on to delete an unchanged sibling `d/g` on the side that kept the directory ("Some synchronizers actually exhibit this behavior, but we find it counterintuitive and feel that just signalling a conflict is safer"). — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Maximality: "a maximal run is one that propagates all non-conflicting changes"; maximal runs are unique, and "Laziness is safe" (doing nothing is always safe). — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Unison manual's three-part conflict test: a path conflicts when (1) it was updated in one replica, (2) it or a descendant was updated in the other, (3) its contents in the two replicas are not identical. Identical changes on both sides are "false conflicts" — Unison silently marks them as synchronized in both archives. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Metadata vs contents: Unison regards "a file's contents and its metadata as an atomic unit for purposes of propagating changes, but not for purposes of defining conflicts" — if metadata was changed identically on both sides and contents on one, no conflict. — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- rclone bisync "normal" rows: a file new / newer / older on one side and unchanged on the other is copied to the other side (the changed version survives, even when it is *older*); a file deleted on one side and unchanged on the other is deleted on the other. "Unusual" rows: changed on both sides but identical → no action ("not considered a 'conflict'"); new or changed on both sides and different → conflict handling; "Path1 deleted AND Path2 changed" ("File is deleted on Path1 AND changed (newer/older/size) on Path2") → "Path2 version survives", implemented as `rclone copy` Path2 → Path1 (and symmetrically). — [rclone bisync docs](https://rclone.org/bisync/)
- Syncthing: a conflict is a file "modified on two devices simultaneously and the content actually differs"; "If the conflict is between a modification and a deletion of the file, and the deletion wins the conflict resolution, the file is renamed to a conflict copy as above." — [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html)
- Dropbox's documented concurrency example of the delete-vs-add-inside race: "Ada deletes a shared folder while Grace writes new data into it. Grace's engine wrongly deletes the folder and loses her change" — a bug class its randomized tester was built to catch; its planner invariant "no spurious deletes": a file that exists only on one side must end up on all sides. — [Dropbox: Testing sync at Dropbox](https://dropbox.tech/infrastructure/-testing-our-new-sync-engine)
- Two offline directory moves that together would form a cycle in the tree (the article's example has two users each moving one folder into another while offline; the folder names came through the page summary and are not relied on here): the old Dropbox engine duplicated each directory and merged the trees; Nucleus keeps the original directories and whichever move is uploaded first decides. Its tester found a real bug in "a concurrent local and remote move of the same directory". — [Dropbox: Rewriting the heart of our sync engine](https://dropbox.tech/infrastructure/rewriting-the-heart-of-our-sync-engine), [Dropbox: Testing sync](https://dropbox.tech/infrastructure/-testing-our-new-sync-engine)
- FreeFileSync's comparison categories (without database): "left only", "right only", "left newer", "right newer", "equal", and "conflict (same date, different size)". — [FreeFileSync manual: Comparison Settings](https://freefilesync.org/manual.php?topic=comparison-settings)

### Inferences
Consolidated table (O = base, A/B = the two sides; "same" = equals base). Derived from the laws above; the action
column is the maximal safe run, with the tools' variants noted.

| A vs base | B vs base | A vs B | Action | Conflict? |
|---|---|---|---|---|
| same | same | — | nothing | no |
| modified | same | — | copy A → B | no |
| same | modified | — | copy B → A | no |
| added | absent (same) | — | copy A → B | no |
| deleted | same | — | delete on B (via trash, §5) | no |
| modified | modified | identical | nothing; record as agreed in the base | no ("false conflict") |
| added | added | identical | nothing; record as agreed | no |
| deleted | deleted | — | nothing; drop from base | no |
| modified | modified | differ | keep both / ask | **yes** |
| added | added | differ | keep both / ask | **yes** |
| deleted | modified | — | Unison: conflict, do nothing. bisync: modified version survives (copied back). Syncthing: conflict copy if the delete wins | **yes** in the formal model |
| dir deleted | file added or modified inside | — | Unison: conflict at the directory, nothing below it touched. Safe practical rule: the directory survives with the new/changed files; unchanged files inside may only be deleted once the user has seen them | **yes** |
| moved (X→Y), content same | same | — | move on B (no copy, no delete) | no |
| moved X→Y | modified at X | — | path-keyed view: "deleted X + added Y" vs "modified X" = delete-vs-modify at X. Id-keyed view (Dropbox): move the node and carry the edit to Y. Safest without ids: move on B, then treat B's edited content as a conflict with Y only if contents differ | tool-dependent |
| moved X→Y | deleted X | — | path-keyed: "deleted" on both at X (agree) + "added Y" on A → Y is copied back to B. Net effect: the file survives at Y. Never resolve to "deleted everywhere" | no data loss if done this way |
| moved X→Y | moved X→Z | — | path-keyed: both deleted X; A added Y, B added Z → file ends up at both Y and Z (a duplicate, no loss). Id-keyed: one wins by order | benign |
| file ↔ directory at same path | any change | — | conflict; Unison notes replacing a file by a directory (or vice versa) is the one non-atomic step | **yes** |

- The safe reading for a photo library: **a deletion only wins against an unchanged file**. Any other pairing with a delete keeps the data. This matches bisync and (via conflict copy) Syncthing, and is stricter than nothing in the formal model.
- "Record identical changes as agreed" is important in practice: after an interrupted run, files already copied look "new on both sides" on the next run; the equality check is what makes the retry a no-op (rclone states exactly this for `--recover`, §7).
- After a conflict, the base must keep its **old** entry for that path (see §7), so the conflict is found again next time rather than one side silently winning.

### Gaps
- No source read gives a complete published table covering moves; the move rows are derived. Unison has no move concept at all in its model (a move is a delete plus a create; its only optimisation is avoiding the byte transfer, §4).
- FreeFileSync's two-way conflict categories when the database shows both sides changed were not found in the manual pages read.

---

## 3. Conflict policies and the naming of the kept copy

### Takeaway
Defaults are conservative: Unison does nothing and asks; rclone bisync keeps both under numbered names; Syncthing,
Nextcloud and Dropbox keep both, giving the loser a "conflict" name. "Newer wins" exists everywhere as an opt-in, never
as the default of a tool designed around safety.

### Cited Findings
- Unison: by default a conflict is left alone for the user; `prefer` resolves conflicts "in favor of root, rather than asking for guidance from the user"; `force` accepts a root or `newer` / `older` ("the file with the later (earlier) modtime", requires `-times`); `copyonconflict`: "keep copies of conflicting files"; `backup` keeps old versions of anything overwritten or deleted, `maxbackups` default 2, default naming `.bak.VERSION.FILENAME`, kept centrally by default (`backuploc` central/local). — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Why "do something" is the wrong default for two replicas: the paper contrasts Unison with synchronizers that "simply overwrite the version with the earlier timestamp", an assumption "justified by the scale on which these systems are intended to be deployed (tens of thousands of replicas, rather than just two)". — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- rclone bisync: `--conflict-resolve` default `none` (options `newer`, `older`, `larger`, `smaller`, `path1`, `path2`); with `none` both versions are kept and renamed. `--conflict-loser` default `num` (options `num`, `pathname`, `delete`); `--conflict-suffix` default `conflict` → `file.txt.conflict1` and `file.txt.conflict2`; `pathname` gives `file.txt.path1` / `file.txt.path2` (and overwrites an existing one, since it does not auto-number); `delete` keeps only the winner and falls back to `num` when no winner can be determined. If the chosen attribute is missing or equal on the two sides, resolution falls back to `none`. The suffix may carry date variables, e.g. `{DateOnly}-conflict` → `myfile.txt.2006-01-02-conflict1`; `{MacFriendlyTime}` avoids characters macOS disallows. — [rclone bisync docs](https://rclone.org/bisync/)
- Syncthing: the loser is renamed "`<filename>.sync-conflict-<date>-<time>-<modifiedBy>.<ext>`"; "The file with the older modification time will be marked as the conflicting file and thus be renamed"; on equal mtimes the device with the larger value of the first 63 bits of its device ID loses. Conflict copies "are treated as normal files after they are created, so they are propagated between devices", because "we don't know which of the conflicting files is the 'best' from the user point of view". `maxConflicts` default 10 (`-1` unlimited, `0` disables conflict copies). — [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html), [Syncthing config](https://docs.syncthing.net/users/config.html)
- Nextcloud desktop: it "will create a conflict file with the local version, download the remote version"; example name `mydata (conflicted copy 2018-04-10 093612).txt`; by default the conflict file "is not uploaded to the server". — [Nextcloud user manual: conflicts](https://docs.nextcloud.com/server/stable/user_manual/en/desktop/conflicts.html)
- Dropbox: the editor's username, "conflicted copy" and the save date are added to the file name; the last version saved is the one that becomes the conflicted copy; the recommended resolution is to compare and merge by hand. — [Dropbox help: conflicted copy](https://help.dropbox.com/organize/conflicted-copy)
- Dropbox case conflicts: the second of two names differing only in case gets "(Case Conflict)" appended. — [Dropbox help: case conflict](https://help.dropbox.com/organize/case-conflict)
- Resilio: its help page describes ".Conflict" files mainly for name clashes (e.g. case-only differences); users report that for concurrent edits the most recent file is copied across and the old one goes into `.sync/Archive` without a warning (forum reports, not specification). — [Resilio help: Conflict files](https://help.resilio.com/hc/en-us/articles/204753629-Conflict-files-in-Sync), [Resilio forum](https://forum.resilio.com/topic/70752-resilio-sync-feature-silently-delete-my-conflicting-change-can-we-do-better/)

### Inferences
- For photos and videos a content merge is never possible, so the only safe automatic policy is **keep both**: the name stays with one version and the other gets a marked name that sorts next to it and keeps the extension (the Nextcloud/Dropbox shape `name (conflicted copy 2026-12-30 093612).jpg` keeps the extension and reads well in a grid; Syncthing's `name.sync-conflict-<date>-<time>-<who>.ext` also keeps it; rclone's `file.txt.conflict1` puts the suffix *after* the extension, which would stop a media app recognising the file type — avoid that shape).
- Name the copy by **which side it came from** (bisync's `pathname` idea; Syncthing's `modifiedBy`) so a user can tell the drive's version from the phone's.
- The conflict copy must exist on both sides after the run and be recorded in the base as an ordinary agreed file, or the next run sees it as a new file again (Syncthing's "treated as normal files" rule).
- "Newer wins" is tempting but relies on trustworthy mtimes across two filesystems (§8); where it is offered, the loser should still go to a recoverable place, as Resilio's Archive and Unison's `backup` do.

### Gaps
- Unison's exact file name for a `copyonconflict` copy was not found in the manual sections read.
- Dropbox's exact current pattern (parenthesised form) is only described in prose by its help page; the precise format string was not confirmed.

---

## 4. Rename / move detection

### Takeaway
Only a stable file identity (Dropbox's node ids; FreeFileSync's filesystem file IDs) makes a move a first-class,
atomic operation. Everyone else sees delete + create and pairs them afterwards by content hash (Syncthing, rclone
`--track-renames`, Unison's `xferbycopying`), which saves the transfer but can still fail open into copy + delete.
File IDs are unreliable on FAT-family filesystems.

### Cited Findings
- Dropbox old engine: a move was a delete at the old place plus an add at the new one; if the delete succeeded and the add was dropped by a transient failure, the file vanished from the server and other devices although it had only been moved. Nucleus keys nodes by unique id; a move is one attribute update applied as one atomic move, with the invariant that a moved folder is visible in exactly one location; a folder move no longer expands into O(n) operations. — [Dropbox: Rewriting the heart of our sync engine](https://dropbox.tech/infrastructure/rewriting-the-heart-of-our-sync-engine), [Dropbox: Testing sync](https://dropbox.tech/infrastructure/-testing-our-new-sync-engine)
- FreeFileSync: detection of moved files requires "Use database file to detect changes" and "the file system must support file IDs"; it does not work where file IDs are not stable — certain moves on FAT cannot be detected, SFTP has none — and then it falls back to copy and delete. "Detection of moved files is not yet possible when synchronizing a folder pair for the first time." — [FreeFileSync manual: Synchronization Settings](https://freefilesync.org/manual.php?topic=synchronization-settings)
- FreeFileSync forum (secondary, via search snippets): on FAT a move changes the file's id and a rename can change it when the new name is long; a file whose id is unchanged is moved/renamed on the other side, otherwise it is deleted there and copied again. — [FreeFileSync forum](https://freefilesync.org/forum/viewtopic.php?p=7377), [FreeFileSync forum](https://freefilesync.org/forum/viewtopic.php?p=40560)
- rclone bisync: "By default, renaming a folder on the Path1 side results in deleting all files on the Path2 side" (and re-copying them under the new name). Fix: `--track-renames`, supported in bisync since v1.66, not available during `--resync`; `--max-delete-renames-aware` (v1.76: "Make `--max-delete` aware of `--track-renames`") leaves guaranteed rename matches out of the delete count. — [rclone bisync docs](https://rclone.org/bisync/), [rclone changelog](https://rclone.org/changelog/)
- Unison: `xferbycopying` ("optimize transfers using local copies", default true) avoids the transfer when "a file with the required contents already exists in the target replica" — i.e. a move is still delete + create, but the create is a local copy found by fingerprint. Known shortcoming: renaming a directory that contains *ignored* files causes those ignored files to be deleted on the other side. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Syncthing: "renaming a file will not cause a retransmission of that file"; blocks are sourced "locally, if another file already has a block with the same hash". A developer on the forum: there is "no rename operation at the protocol level, we have to deduce a rename from add and delete with the same content"; the pair must land in the same batch. Reported failure modes (forum): for a large file the rename can break if scanning takes more than 60 seconds, because the old file may be deleted before the new one is known to have the same contents; moving between two synced folders is not specially handled and "most files will most likely get re-downloaded". — [Syncthing FAQ](https://docs.syncthing.net/users/faq.html), [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html), [Syncthing forum: file renames/moves](https://forum.syncthing.net/t/file-renames-moves/20463), [Syncthing forum: retransmits large files on rename](https://forum.syncthing.net/t/syncthing-retransmits-large-files-on-rename/14577)
- git-annex takes the content-addressed route to its end: a file's content is tracked by key and dropping it from one repository is refused unless enough other copies can be verified to exist right now — with a drive unplugged: "Could only verify the existence of 0 out of 1 necessary copies"; `numcopies` default 1; `--force` bypasses. — [git-annex-drop(1)](https://manpages.debian.org/unstable/git-annex/git-annex-drop.1.en.html), [git-annex-numcopies(1)](https://man.archlinux.org/man/extra/git-annex/git-annex-numcopies.1.en)

### Inferences
- Reliability ranking for a drive ↔ phone pair: (1) file id on a filesystem that keeps them stable (APFS on both sides) — exact, cheap, but not available on exFAT/FAT and not preserved by "copy then delete" between volumes; (2) full content hash — exact but costly for multi-GB videos; (3) size + mtime (+ same file name, different folder) — cheap and very good for camera media, because a moved file keeps its size and mtime, but it can pair two different files that happen to share size and mtime (burst frames, re-exports), so a heuristic match should be **confirmed** before it is trusted (e.g. hash the head and tail blocks, or the whole file when small) and must be unambiguous (exactly one candidate on each end).
- How tools avoid copy + delete: pair each "deleted at X" with an "added at Y" on the same side whose identity matches, and execute it on the other side as a rename **before** any copies or deletions are planned; whatever is left unpaired is handled as ordinary add/delete. Do moves first, deletions last.
- A failed pairing must degrade to "copy new, then delete old" in that order — never delete first (Dropbox's lost-file bug was exactly delete succeeded / add failed).
- A directory rename should be recognised as one event (all children pair with the same prefix change) so the other side does a single directory rename; this also keeps the deletion count honest for the safety valve in §5 (rclone needed `--max-delete-renames-aware` for exactly this reason).
- Sidecar metadata keyed by path must be re-keyed by the same move list, in the same step.

### Gaps
- No vendor document was found that quantifies false-match rates for size+mtime move heuristics.
- Whether iOS exposes a stable file id for files on an exFAT external drive was not researched here.
- Resilio's rename detection is undocumented publicly.

---

## 5. Safety valves against mass deletion; "emptied on purpose" vs "not mounted / listing failed"

### Takeaway
Every mature tool has an explicit "this looks like a disaster, stop" check that runs before any deletion: a marker
file/dir that must be present, a refusal to sync against an empty listing, a percentage cap on deletions, and a
recoverable place for whatever is deleted. None of them infers intent from an empty folder — they require proof that
the replica is really there.

### Cited Findings
- rclone bisync `--max-delete`: default 50 %; if more than that share of prior files would be deleted on either side, bisync aborts without making changes; `--force` bypasses. v1.76: "Reject `--max-delete` above 100". — [rclone bisync docs](https://rclone.org/bisync/), [rclone changelog](https://rclone.org/changelog/)
- rclone bisync `--check-access`: requires matching `RCLONE_TEST` files (name set by `--check-filename`, default `RCLONE_TEST`) to be found on both sides before anything is done; they are not created automatically — the user places them. — [rclone bisync docs](https://rclone.org/bisync/)
- rclone bisync empty listing: "Empty current PathN listing. Cannot sync to an empty directory: X.pathN.lst" — the run fails. "All files changed" check: if all prior existing files changed on either side, it aborts "without making any changes" (override with `--force` or `--resync`; `--dry-run` advised first). — [rclone bisync docs](https://rclone.org/bisync/)
- rclone bisync `--backup-dir1` / `--backup-dir2`: deleted or overwritten files are moved there instead of being removed; each must be on the same remote as its path. — [rclone bisync docs](https://rclone.org/bisync/)
- Unison `confirmbigdel` (default true): asks for extra confirmation "if it appears an entire replica was deleted" before propagating; in `batch` mode the sync is aborted instead; with `path` preferences the same check applies to those top-level paths. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Unison on removable media: "Using Unison removable media such as USB drives can be dangerous unless you are careful" — if the directory is missing, Unison may treat the whole directory as deleted and delete it from the other replica; the `mountpoint` preference names a relative path that must exist in both replicas, else "the Unison run will abort". Also `nodeletion <root>`, `nocreation`, `noupdate` to forbid a class of operation on one root. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Syncthing folder marker: it "must know whether you have really deleted all of your files"; if the marker (`.stfolder`, option `markerName`) is missing it "will stop syncing it until the `.stfolder` reappears"; after the marker returns "missing files will be considered deletions". Removing and re-adding the folder treats it as new and merges its files with the remote ones. — [Syncthing FAQ](https://docs.syncthing.net/users/faq.html), [Syncthing config](https://docs.syncthing.net/users/config.html)
- Syncthing `ignoreDelete` (default false): the device ignores other devices' deletions — "Enabling this is highly discouraged - use at your own risk." `minDiskFree`: the folder stops when free space drops below the threshold (example default 1 %). — [Syncthing config](https://docs.syncthing.net/users/config.html)
- Syncthing versioning: Trash Can / Simple / Staggered / External; old versions go to `.stversions` inside the folder by default; "Versioning applies to changes received from other devices" — a local edit or delete is not archived. — [Syncthing: File Versioning](https://docs.syncthing.net/users/versioning.html)
- FreeFileSync versioning of deleted/overwritten files: naming conventions "Replace", "Time stamp [File]" (`D:\Revisions\Folder\File.txt 2020-12-11 111111.txt`) and "Time stamp [Folder]" (`D:\Revisions\2020-12-11 111111\Folder\File.txt`); the Recycle Bin option exists only for local drives. — [FreeFileSync manual: Versioning](https://freefilesync.org/manual.php?topic=versioning)
- Resilio: files deleted because of another peer are copied into the Archive and by default stay there 30 days; its own troubleshooting article lists path changes and job changes as causes of unexpected mass deletions, undone only by "manually restoring files from the Archive". — [Resilio help: Folder Preferences](https://help.resilio.com/hc/en-us/articles/205458125-Folder-Preferences), [Resilio: how can it happen that files got deleted](https://www.resilio.com/documentation/content/troubleshooting/general/how_can_it_happen_that_files_got_deleted_from_the_sync_folder_and_what_to_do_next/)
- rsync (one-way) has the same family of guards: `--max-delete` ("don't delete more than NUM files") and deletions are skipped on I/O errors unless `--ignore-errors` ("delete even if there are I/O errors") is given. — [rsync(1)](https://download.samba.org/pub/rsync/rsync.1)

### Inferences
Checks worth having, in the order they should run, before any plan is acted on:
1. **Replica really present**: a marker the tool itself placed inside each replica (Syncthing `.stfolder`, bisync `RCLONE_TEST`, Unison `mountpoint`) must be readable on both sides. A missing marker means "not mounted / wrong folder / listing failed", never "everything was deleted". The marker should carry the pair's identity so a different folder with the same name is not accepted.
2. **Listing completed without error**: any enumeration error anywhere in the subtree aborts the run (rsync skips deletions after I/O errors for this reason). A partial listing is the classic source of phantom deletions.
3. **Empty side with a non-empty base** → refuse (bisync's "Cannot sync to an empty directory"; Unison's whole-replica check).
4. **Share of deletions over a threshold** (bisync default 50 % of prior files, per side) → stop and require an explicit, informed override. Count deletions after move pairing so a renamed folder does not trip it. For a small folder an absolute floor is sensible too (a 50 % rule on 2 files is noise).
5. **Every propagated deletion goes somewhere recoverable** (trash / versions folder with retention: Syncthing `.stversions`, Resilio 30-day Archive, FreeFileSync time-stamped revisions, bisync `--backup-dir`) — on the side where the deletion is *applied*, since that is the copy the user did not delete themselves.
- "Emptied on purpose" can only be distinguished by evidence that the container is intact (marker present, listing clean) plus the user's confirmation; no tool decides this automatically.

### Gaps
- FreeFileSync has a "significant difference / folder not found" warning set, but the manual pages read did not state its thresholds; not confirmed here.
- No source gives a rationale for bisync's 50 % figure.

---

## 6. First sync with no base snapshot

### Takeaway
With no archive the only safe assumption is "nothing is known to have been deleted": take the union, never delete;
files present on both sides with different content are conflicts (Unison) or resolved by an explicit, chosen rule
(rclone `--resync-mode`).

### Cited Findings
- Unison with no archive (first run, or archives deleted / unreadable / in an old format): it behaves as if both replicas were empty at the last sync — files in only one replica propagate to the other; files in both but unequal are marked as conflicts. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- rclone bisync `--resync`: makes both paths contain a matching superset — Path2-only files are copied to Path1, then Path1 is copied to Path2; "`--resync` will only _copy_ (not _sync_) each side", i.e. nothing is deleted. For files on both sides that differ, `--resync-mode` decides: `path1` (the default when `--resync` is given), `path2`, `newer`, `older`, `larger`, `smaller`; files on only one side are always copied. It should be used only for a first run, after changing filters, or to recover from an error. Conflict-resolution flags do not apply during a resync, and `--track-renames` is unavailable. — [rclone bisync docs](https://rclone.org/bisync/)
- Hazard of re-baselining: because a resync is a union, a file deleted on one side before the resync comes back from the other. — follows from the copy-only wording in [rclone bisync docs](https://rclone.org/bisync/)
- Syncthing: a folder that is removed and re-added is treated as "new" and its files are merged with the remote ones. — [Syncthing FAQ](https://docs.syncthing.net/users/faq.html)
- FreeFileSync: database files exist only from the second sync on; moved-file detection is not possible on the first sync. — [FreeFileSync manual: Synchronization Settings](https://freefilesync.org/manual.php?topic=synchronization-settings)

### Inferences
- "No base" and "base lost / unreadable / for a different folder" must all take the same union path; a missing or vanished local copy must be read as "no base", not as "everything was deleted".
- bisync's default of letting Path1 overwrite differing files during a resync is a weaker choice than Unison's for irreplaceable media: on the first sync, same-path-different-content files should be kept both (conflict copies), or compared by content first since many will be byte-identical with different mtimes.
- Identical files found on both sides at first sync should be recorded in the base without copying (compare size, then hash if mtimes differ).

### Gaps
- None material; both primary tools document this clearly.

---

## 7. Crash safety and resumability

### Takeaway
Two rules recur: (1) a file is written under a temporary name and renamed into place only when complete, so a path
always holds either the old or the new content; (2) the base is updated only for paths whose action actually
succeeded — failed or conflicting paths keep their old base entry — and the base is written last, atomically.

### Cited Findings
- Unison invariants: at every moment each path has either its original contents or its correct final contents; the on-disk archive is either unchanged or updated to reflect successfully synchronized paths; "it is safe to interrupt Unison at any time, either manually or accidentally". Transfers go to a temporary file on the receiving side and are then "atomically moving them into place"; the archives are updated last. Interrupted runs may leave `.tmp` working files that are safe to delete. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- How the new archive is computed when a run is partial: "for each path where the new replicas a′ and b′ agree, we take their common value as the contents of this path in the archive; where they do not agree, copy the contents from the input archive o" — "update the 'last synchronized state' of just those files for which synchronization actually succeeded, while retaining the previous 'last synchronized state' for paths that were left unequal". — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Re-check before acting: Unison "double-checks, just before making any change to that path in a replica, that the contents of the path (in both replicas) are still the same as when it detected updates"; if a file changed during the sync it signals a failure for that file and a re-run propagates the latest change. The paper notes the check "is not completely reliable" (a change can land between the check and the write). — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf), [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- The one non-atomic case: rename-into-place is atomic over an existing *file* on Unix, but not over a directory (and on Windows not over anything), so "the old file must be deleted or renamed to a backup version. If the host happens to crash between these two system calls, the replica will be left with nothing at this path". Unison records that it is in such a window: a `DANGER.README` file is left in its `.unison` directory when a file is being replaced by a directory or vice versa. — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf), [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Two classes of failure: "A transient failure (unreadable file, etc.) is local to one path and can be handled simply by skipping this path. Synchronization of other paths can be continued safely"; fatal errors stop the run "leaving the filesystem and archive in a clean state". — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Unison locks: lock files left by an interrupted run stop the next run and ask for manual intervention unless `ignorelocks` ("dangerous!") is set; `retry N` re-tries failed paths; `maxerrors` default 1 per directory transfer. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- rclone bisync before v1.66 → after: v1.66 made it "much more resilient to changes that happen during a bisync run, and far less prone to critical errors / undetected changes"; "final listings are now generated from sync results, to avoid needing to re-list"; it uses a "snapshot" model so changes missed in one run are picked up by the next. — [rclone v1.66 release notes](https://forum.rclone.org/t/rclone-v1-66-release/44987), [rclone bisync docs](https://rclone.org/bisync/)
- rclone bisync error classes: critical errors (e.g. a file copy/move failing) rename the listings to `.lst-err`, which "blocks any future bisync runs" until a `--resync`; exit codes 0 success, 1 non-critical (a rerun may succeed), 2 usage, 7 critical (requires `--resync`). `--resilient`: "it will not lock out future runs" after less-serious errors (failed access checks, missing listings, filter changes). `--recover`: keeps "one 'backup' listing at all times, representing the state of both paths after the last known successful sync" and retries from it after a sudden interruption; files already transferred then look "new or changed on both sides" and the equality check resolves them; it "carries with it a slightly increased chance of having conflicts". Graceful shutdown on `SIGINT` ("will use best efforts to exit cleanly before the timer runs out"). Lock file `PATH1..PATH2.lck` holding the PID; `--max-lock` (0 = never expires; minimum 2m) lets stale locks expire. `--check-sync` (default true) verifies at the end "that all of the same files exist in both the Path1 and Path2 history listings". — [rclone bisync docs](https://rclone.org/bisync/)
- Recent bisync correctness fixes that show what goes wrong in practice: "Fix failed transfers of empty files being recorded as synced" (v1.75.1); "Fix conflict winner missing from listings when Path2 wins", "Fix listings ignoring a modtime less than 1s older", "Fix endless retry loop for skipped files", "Fix `--conflict-resolve` comparing a zero size or modtime" (v1.76.0). — [rclone changelog](https://rclone.org/changelog/)
- rclone warns against in-place writes in a two-way sync: with `--inplace` on local/FTP/SFTP "partial files may propagate"; and "Files that **change during** a bisync run may result in data loss." — [rclone bisync docs](https://rclone.org/bisync/)
- Syncthing: "Syncthing never writes directly to a destination file. Instead all changes are made to a temporary copy which is then moved in place over the old version." Temp names `.syncthing.original-filename.ext.tmp` (Windows `~syncthing~…`), or `.syncthing.<hash>.tmp` when too long; kept "for up to a day" after an error (`keepTemporariesH` 24) so data need not be fetched again; names with those prefixes are never synchronised. Each block is verified against its hash as it arrives; a mismatch is discarded. — [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html), [Syncthing config](https://docs.syncthing.net/users/config.html)
- rsync: default update method is "creating a new copy of the file and moving it into place when it is complete"; `--inplace` leaves the file "in an inconsistent state during the transfer" and "left that way if the transfer is interrupted"; `--partial` / `--partial-dir` keep partial files for resumption. — [rsync(1)](https://download.samba.org/pub/rsync/rsync.1)
- Dropbox: "moves as delete + add" plus a transient failure between the two lost files; its tester injects filesystem errors, reorders responses and simulates crashes by snapshot/restore, and checks convergence and "no spurious deletes"; it cannot validate fsync placement. — [Dropbox: Rewriting the heart](https://dropbox.tech/infrastructure/rewriting-the-heart-of-our-sync-engine), [Dropbox: Testing sync](https://dropbox.tech/infrastructure/-testing-our-new-sync-engine)

### Inferences
- **Per-path base update** is the model that makes a pulled cable harmless: after each action completes and is verified, that path's base entry (on both sides) becomes the agreed value; a path whose action failed, was skipped, or conflicted keeps its previous base entry. Persisting the base after every file is not required — what matters is that, if the run dies, the base on disk never claims agreement for a path that was not actually brought into agreement. Since "identical on both sides ⇒ record as agreed, no action" (§2) is part of the algorithm, a base that is *behind* reality is self-healing on the next run (already-copied files compare equal), whereas a base that is *ahead* of reality turns a missing file into a "deletion". So: write the base late or checkpoint it, but never early.
- The base file itself must be replaced atomically (write temp → flush → rename) and ideally kept with one previous generation (bisync's single backup listing for `--recover`).
- A half-copied file must never appear under its final name: temp name in the destination directory (same volume, so the rename is atomic), a recognisable prefix/suffix that the scanner ignores, and a sweep of stale temp files at the start of the next run. Without this, the next scan sees a truncated file as "new/modified on that side" and copies the damage back — the single most dangerous resumability bug in two-way sync.
- Before applying each action, re-stat the source and the destination against what the plan saw (Unison's double-check). If either moved, skip that path this run.
- Order of operations that keeps every intermediate state safe: create directories → moves/renames → copies (temp + rename) → deletions last (to trash) → remove emptied directories → write base. Deleting last means an interruption can only leave extra files, never missing ones.
- Replacing a file with a newer version on a filesystem/API where rename-over is not atomic needs the old version moved aside first (to trash), then the new one renamed in; a crash between the two leaves the path empty *with the old version recoverable* — and the base must still hold the old entry so the next run sees "missing here, present there, base = old" → it will be read as a local deletion of an unchanged-on-other-side file unless the tool records the in-flight step (Unison's `DANGER.README`). A small intent journal ("replacing X") written before and cleared after closes this hole.
- A lock that names its owner and can be judged stale (bisync `.lck` + `--max-lock`) prevents two runs over the same pair; on a phone a lock left by a killed app must expire rather than block forever.

### Gaps
- Unison's handling of partially transferred large files (resuming rather than restarting) was not found in the manual sections read.
- The bisync docs read did not describe `.lst-new`/`.lst-old` file mechanics in detail beyond the "one backup listing" statement.
- No source read describes fsync discipline on removable exFAT media for sync tools.

---

## 8. Timestamp pitfalls across filesystems; when to hash; keeping hashing cheap

### Takeaway
mtime equality must be tested with a tolerance matched to the coarser filesystem (2 s for FAT; tools use a 1–2 s
window), and FAT/exFAT local-time storage can shift times by whole hours (DST/time zone), which tools treat as a
separate, exact-shift rule rather than a wider tolerance. Hash only when cheap attributes disagree or cannot be trusted.

### Cited Findings
- FAT stores modification times at 2-second granularity; exFAT has 10 ms granularity (a 0–199 count of 10 ms steps added to a 2-second base) and a UTC-offset field in 15-minute steps whose high bit says whether the offset is valid — when it is not, the time is effectively local with no known offset. — [Wikipedia: exFAT](https://en.wikipedia.org/wiki/ExFAT), [exFAT format notes (keramics)](https://keramics.github.io/exfat.html), [Autopsy issue #7886](https://www.github.com/sleuthkit/autopsy/issues/7886)
- rsync `--modify-window`: timestamps are equal when they differ "by no more than the modify-window value"; default "is 0, which matches just integer seconds"; "Specifying 1 is useful for copies to/from MS Windows FAT filesystems"; a negative value compares nanoseconds. rsync's BUGS section: transfers to FAT "may re-sync unmodified files" (pointing to this option). A long-standing bug report asks for it to default to 1 on FAT; some list posters use 2. — [rsync(1)](https://download.samba.org/pub/rsync/rsync.1), [rsync bug 12915](https://lists.samba.org/archive/rsync/2017-July/031267.html)
- Syncthing `modTimeWindowS`: "Default is `2` on Android when the folder is located on a FAT partition, and `0` otherwise." — [Syncthing config](https://docs.syncthing.net/users/config.html)
- FreeFileSync on DST: sync tools often see "±1-hour shifts in file times after a Daylight Saving Time (DST) change" because "NTFS stores file times in UTC format, while FAT stores them in local time" (FAT32 and exFAT), and "Windows uses the current DST status and time zone for these calculations". Fix: the "Ignore time shift" comparison setting — "File times must be equal or differ by exactly the specified time shift to be considered the same"; it "should not be confused with a time interval or tolerance" — or use the same filesystem type on both sides. — [FreeFileSync manual: Daylight Saving Time](https://freefilesync.org/manual.php?topic=daylight-saving-time)
- Unison's `fat` preference bundles what a FAT replica needs: `perms = 0`, `dontchmod = true`, `ignorecase = true`, `links = false`, `ignoreinodenumbers = true`. Unison compares only timestamps taken from the same host and assumes each clock runs forward; `times` propagates file (not directory) modification times. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- Unison's content-first definition: modification time is not an update by itself; with fast checking, times are a first pass and "fingerprints are compared for possibly changed files". — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- rclone bisync hashing controls: `--compare size,modtime,checksum`; `--no-slow-hash` skips checksums where they are slow to compute (local disk is such a backend); `--slow-hash-sync-only` ignores slow hashes for listings and deltas but still uses them during the actual sync calls; `--download-hash` computes MD5 by reading the file where no checksum exists. Without `modtime`, bisync can tell "changed" from "unchanged" but not "newer" from "older". A recent fix: "Fix listings ignoring a modtime less than 1s older". — [rclone bisync docs](https://rclone.org/bisync/), [rclone changelog](https://rclone.org/changelog/)
- Syncthing rehashes a file only when "modification time, size or permission bits" changed, and hashes in blocks so unchanged blocks are reused. — [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html)
- FreeFileSync: "File content" comparison is the fallback "when modification times are unreliable"; same-size files can still differ. — [FreeFileSync manual: Comparison Settings](https://freefilesync.org/manual.php?topic=comparison-settings)

### Inferences
- **Compare each side with its own base entry**, not side against side. A file's mtime as read back from the drive after the copy is the number to store in the drive's base; the phone's read-back mtime goes in the phone's base. Then "unchanged" is an exact comparison within one filesystem, and rounding (2 s, 10 ms, ns) never produces phantom changes. Cross-side mtime comparison is needed only for first sync, conflict ordering and "newer wins", and there it needs the tolerance (≥ 2 s when either side may be FAT/exFAT) and the whole-hour-shift rule (treat differences of exactly ±1 h, or the zone offset, with equal size as "same" pending a hash).
- After copying, set the destination's mtime from the source and then **re-read** it for the base; never store the value you asked for.
- When to hash (cheap-first ladder): (a) size differs → changed, no hash needed; (b) size equal, mtime equal within the side's own precision → unchanged, no hash; (c) size equal, mtime differs → hash to decide whether it is a real change or only a touched/shifted time (this turns DST/time-zone storms and metadata-only rewrites into no-ops); (d) add/add at first sync or conflict candidates → hash before declaring a conflict; (e) move-pairing confirmation.
- Keeping (c)–(e) cheap for multi-GB video: a partial fingerprint (size + first and last N KB, optionally a few interior samples) is enough to *reject* equality quickly and is a common duplicate-finder technique, but equality used to justify **not copying** or **deleting a "duplicate"** should rest on a full hash; cache full hashes in the base keyed by (size, mtime) so each file is read once.
- A capture-date rewrite or other in-place metadata edit changes size and/or mtime and is a real "modified" — it must propagate as a content change (and is a conflict if both sides did it differently).

### Gaps
- FreeFileSync's often-quoted built-in 2-second FAT tolerance was not found in the manual pages read; unconfirmed here.
- APFS's nanosecond timestamp resolution and how iOS reports exFAT times (UTC-offset handling) were not confirmed from a primary source in this session; Microsoft's exFAT specification text itself was not reached (secondary sources agree on 10 ms).
- No tool documentation read endorses a specific partial-hash scheme; that part is inference.

---

## 9. Verification after copy

### Takeaway
Transfer-time verification is standard (rsync whole-file checksum, Syncthing per-block hash); read-back verification
from the destination medium is not the default anywhere and has to be chosen.

### Cited Findings
- rsync: "rsync normally verifies that each transferred file was correctly reconstructed on the receiving side by checking a whole-file checksum that is generated as the file is transferred"; this "has nothing to do with" `--checksum`'s before-the-transfer "Does this file need to be updated?" check. — [rsync(1)](https://download.samba.org/pub/rsync/rsync.1)
- Syncthing: received or copied blocks are verified against their expected SHA-256; mismatches are discarded and another source is sought. — [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html)
- rclone bisync: `--check-sync` (default true) only checks that the two history *listings* contain the same files — "It checks only listing snapshots, not the actual remotes"; with `--compare checksum` hashes take part in change detection; `--slow-hash-sync-only` still uses hashes "during sync calls" (i.e. the copy step compares them). — [rclone bisync docs](https://rclone.org/bisync/)
- Unison: fingerprints define "contents"; a file that changed during transfer fails for that run and is retried. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- git-annex refuses to remove the last verifiable copy: a drop needs the required number of other copies to be confirmed present at that moment. — [git-annex-drop(1)](https://manpages.debian.org/unstable/git-annex/git-annex-drop.1.en.html)

### Inferences
- Minimum after each copy: destination size equals source size, and the source's size/mtime are unchanged since the plan (it was not being written). Stronger, and proportionate before anything is *deleted or replaced on the strength of the copy*: hash the source while reading it for the copy (free), then read the destination back and compare — rsync's check covers the stream, not what the medium actually stored; a removable drive is where the difference matters.
- git-annex's rule generalises: never remove or replace one side's version until the other side's copy has been verified to exist and match.

### Gaps
- FreeFileSync has an optional "verify copied files" setting, but it was not located in the manual pages read; unconfirmed here.
- Unison's exact post-transfer verification wording was not in the sections read.

---

## 10. Case sensitivity and Unicode normalization

### Takeaway
Tools either refuse/flag names that collide after case folding (Unison, Dropbox "(Case Conflict)", Syncthing's
case checks) or normalise names on scan (Syncthing `autoNormalize`, rclone's default Unicode normalisation). None of
them silently lets one of two colliding files overwrite the other.

### Cited Findings
- Unison: "Windows won't allow two different files to have the 'same' name"; Unison "detects this situation for you, and reports that it cannot synchronize the files" (rename one, or ignore them). `ignorecase` defaults to automatic: case-insensitive "if either host is running Windows or OSX". `unicode` default true: "case insensitive file comparisons assuming Unicode encoding". Names illegal on one side (e.g. colons on Windows) are handled like case conflicts. — [Unison manual](https://raw.githubusercontent.com/bcpierce00/unison/documentation/unison-manual.html)
- The Unison paper names the "spelling" of file names as metadata: capitalization "is insignificant when reading and writing files but significant when listing contents of directories". — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- rclone bisync: "As of `v1.66`, case and unicode form differences no longer cause critical errors"; behaviour follows `rclone sync` via `--fix-case`, `--ignore-case-sync` and `--no-unicode-normalization`. — [rclone bisync docs](https://rclone.org/bisync/)
- Syncthing `autoNormalize` (default true): "Automatically correct UTF-8 normalization errors found in file names" — "such files are renamed to the correctly normalized form during scanning"; the forms "differ primarily between Mac and everything else", and trouble typically starts when files move between a Mac and Windows "via a USB stick" without conversion. `caseSensitiveFS` (default false) only turns *off* "the extra safety checks for case insensitive filesystems"; Syncthing tries to detect and prevent case-only collisions on Windows and macOS. — [Syncthing: autoNormalize](https://docs.syncthing.net/advanced/folder-autonormalize.html), [Syncthing config](https://docs.syncthing.net/users/config.html), [Syncthing: caseSensitiveFS](https://docs.syncthing.net/advanced/folder-caseSensitiveFS.html)
- Syncthing users do report duplicates in different normalization forms and "UTF8 encoding conflict with another item" errors (forum reports). — [Syncthing forum](https://forum.syncthing.net/t/item-has-utf8-encoding-conflict-with-another-item/14134)
- Dropbox: two names differing only in case "can't [be stored] in the same place in the Dropbox folder on Windows, Mac"; one is "appended with the words (Case Conflict)". — [Dropbox help: case conflict](https://help.dropbox.com/organize/case-conflict)
- Case folding is not uniform even on Apple filesystems: case-insensitive HFS+ and APFS fold differently (a write-up reports HFS+ uses common case folding while APFS uses full case folding, e.g. `strasse`/`straße`). — [Eclectic Light: HFS+ and APFS handle case-insensitivity differently](https://eclecticlight.co/2026/12/07/hfs-and-apfs-handle-case-insensitivity-differentlly/) (search snippet only)

### Inferences
- Match paths between base, side A and side B on a **comparison key** (Unicode-normalised, e.g. NFC, and case-folded) while storing and displaying each side's own spelling; write a new file under the source's spelling and then re-list to learn what the destination filesystem actually stored.
- Two entries on one side that map to the same key (possible on a case-sensitive or normalisation-preserving volume) must be flagged and left alone, not synced — copying both to an insensitive side makes the second overwrite the first.
- A case-only or normalisation-only rename (`IMG_1.JPG` → `img_1.jpg`) should be recognised as a rename of the same key, not as delete + add; on a case-insensitive filesystem it must be performed as a rename (often via a temporary name), never as "copy new then delete old", because the "new" and "old" are the same file there.
- Sidecar metadata keyed by path needs the same comparison key, or tags silently detach when the two sides spell a name differently.

### Gaps
- No primary Apple source was read for how iOS presents exFAT names (normalisation form returned by directory enumeration); needs a device test.
- Syncthing's exact algorithm when a normalised name collides with an existing one is not documented on the page read.

---

## 11. Merging path-keyed sidecar metadata (tags, favourites, captions)

### Takeaway
Small per-file label stores are merged like any replicated key-value data: either a three-way merge against the same
base snapshot used for files, or per-key last-writer-wins with stamps and tombstones. Both need removals to be
representable (a base, or a tombstone), or a deleted tag comes back.

### Cited Findings
- The create/delete ambiguity applies to any replicated set: without the common original state a synchronizer cannot tell an addition on one side from a removal on the other — the reason every state-based synchronizer keeps an archive. — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- LWW-Element-Set: an add set and a remove set, each entry with a timestamp; an element is present if it is in the add set and either absent from the remove set or removed earlier than its latest add; merge = union of both sets; on equal timestamps the set is "biased towards additions or removals"; re-insertion is allowed. — [Wikipedia: Conflict-free replicated data type](https://en.wikipedia.org/wiki/Conflict-free_replicated_data_type)
- 2P-Set: add set and remove ("tombstone") set, merge by union; remove wins and an element can never be re-added. OR-Set: each add gets a unique tag, a remove moves the tags it has *observed* to the remove list, merge by union, present iff some add-tag is not removed — so an add concurrent with a remove survives. Tombstone metadata can only be discarded once all replicas are known to have seen it, and may otherwise grow. — [Wikipedia: Conflict-free replicated data type](https://en.wikipedia.org/wiki/Conflict-free_replicated_data_type)
- A per-property last-writer-wins scheme is used in production for object properties (Figma's is described as "akin to an LWW register"). — [Wikipedia: Conflict-free replicated data type](https://en.wikipedia.org/wiki/Conflict-free_replicated_data_type)
- Unison treats file metadata as separate from contents for conflict purposes: the same metadata change on both sides plus a content change on one is not a conflict. — [Pierce & Vouillon](https://www.cis.upenn.edu/~bcpierce/papers/unisonspec.pdf)
- Syncthing propagates conflict copies as ordinary files because resolution happens on one device but must hold everywhere — the same reasoning applies to merged metadata: the merged result has to be written to both sides and become the new base. — [Syncthing: Understanding Synchronization](https://docs.syncthing.net/users/syncing.html)

### Inferences
- **Three-way merge against the files' base** (base tags, side A tags, side B tags, per path): for a *set-valued* field (tags) the merge is `result = (A ∩ B) ∪ (A − base) ∪ (B − base)` — everything both still have, plus what either added; anything one side removed (in base, missing on that side) is dropped unless the other side re-added it. This gives add-wins-over-concurrent-remove semantics (OR-Set-like) without tombstones, because the base plays the tombstone role. For a *scalar* field (caption, favourite flag): if only one side differs from base take it; if both differ and are equal take it; if both differ and disagree, pick deterministically (a per-field stamp if there is one, otherwise a fixed side) — and for free text, losing a caption is worse than keeping an odd one, so prefer the non-empty value and, when both are non-empty and different, the later-stamped one.
- **Per-key stamps (LWW) with tombstones** is the alternative when no shared base exists for the metadata (e.g. a third program also edits one side): each key carries `{value, at}`; removal is a stamped empty value, not an absent key; later stamp wins; ties broken by a fixed bias. Its weakness is clocks — two devices with skewed clocks can make an older edit win — so stamps should be used to order edits *of the same field* only, and a device whose clock is obviously wrong should not be allowed to produce far-future stamps.
- The two can be combined: three-way merge decides *whether* each side changed; stamps are consulted only for the both-changed-differently case.
- Metadata must follow the files' move list: re-key base, A and B entries from old path to new path **before** merging, or a moved file's tags are read as "removed at X" + "nothing at Y".
- A file deleted by the sync should keep its metadata with the trashed copy (so a restore brings the tags back), and a file that exists on only one side at merge time must not have its metadata interpreted as "all removed" on the other.
- A metadata-only difference must never make the *file* look modified (and vice versa): keep the two comparisons separate, as Unison does for contents vs. metadata.
- The merged metadata base should be committed in the same step as the file base (§7), so an interrupted run cannot leave the two disagreeing about which paths exist.

### Gaps
- No file-sync tool among those studied ships a documented scheme for merging application-level sidecar databases; the CRDT literature is the only sourced basis, and the recommendations above are synthesis.
- No source was found that quantifies clock-skew problems for LWW between a phone and a file written by a desktop onto a removable drive.

---

## Cross-cutting notes on the other tools named in the brief

### Takeaway
Resilio and git-annex add little algorithmic detail that is public and relevant; both reinforce the same two rules —
deleted files go to a retained archive, and a copy is never dropped unless another is verified.

### Cited Findings
- Resilio: deletions arriving from another peer are copied to the Archive for 30 days by default; turning that off means such files are removed outright. Users report silent overwrite of the older of two concurrently edited files, the loser landing in `.sync/Archive` (forum reports). — [Resilio help: Folder Preferences](https://help.resilio.com/hc/en-us/articles/205458125-Folder-Preferences), [Resilio forum](https://forum.resilio.com/topic/70752-resilio-sync-feature-silently-delete-my-conflicting-change-can-we-do-better/)
- git-annex: before dropping content it verifies enough other copies exist; with the drive unplugged the drop is refused. — [git-annex-drop(1)](https://manpages.debian.org/unstable/git-annex/git-annex-drop.1.en.html)
- Dropbox's testing lessons that transfer to any sync engine: make the planner a pure function from (base, local, remote) to a batch of operations; test it by generating one random tree and perturbing it into the other two; apply operations in shuffled order assuming success; assert termination, convergence (all three trees equal) and no spurious deletes; make every random test reproducible from a seed. — [Dropbox: Testing sync at Dropbox](https://dropbox.tech/infrastructure/-testing-our-new-sync-engine)

### Inferences
- A sync planner written as a pure function of three listings is directly testable off-device with the Dropbox recipe (random tree → perturb → plan → apply in memory → assert converged and nothing present on only one side was lost), which is valuable when the real thing can only be exercised with a drive plugged into a phone.
- Checklist distilled from all sections, for auditing an existing base + two sides design:
  1. A change is "differs from this side's base", never "differs from the other side".
  2. Deletion wins only against an unchanged file; delete-vs-modify keeps the file.
  3. Both-changed-identically and both-added-identically are recorded as agreed with no action.
  4. Both-changed-differently keeps both, the loser under a side-named, extension-preserving conflict name present on both sides afterwards.
  5. A deleted directory with new/changed files inside survives with those files.
  6. Moves are paired (id, else confirmed size+mtime, else hash) and executed as renames before copies; unpaired halves fall back to copy-then-delete in that order.
  7. Pre-flight: marker present on both sides, listings error-free, no empty side against a non-empty base, deletions under a threshold counted after move pairing.
  8. Every applied deletion or replacement goes to a retained trash on the side where it is applied.
  9. No base ⇒ union, no deletions; differing same-path files are conflicts.
  10. Copies via temp name + atomic rename; temp names ignored by scans and swept at start.
  11. Re-check source and destination just before each action; skip the path if either moved.
  12. Base updated only for paths that succeeded and verified; written atomically, last; one previous generation kept.
  13. mtimes compared per side against that side's read-back base value; cross-side comparisons use a ≥ 2 s tolerance and an exact whole-hour-shift rule; hash when size matches but time does not.
  14. Paths matched on a normalised, case-folded key; colliding names flagged, case-only renames done as renames.
  15. Metadata re-keyed by the move list, then merged three-way against the same base; merged result written to both sides and committed with the file base.

### Gaps
- Resilio and git-annex were covered only through help pages, man pages and forum posts; no design documents were read.
- ownCloud/csync design notes could not be fetched.
