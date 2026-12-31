"""Photo Browser for Mac's menu bar — the Mac way to find everything: File, Edit, View, Go, Photos, Window, Help. Every
command acts on the pane you're in (the one with the blue FROM/TO chip) and what's selected there, as
Finder's menus do, and greys out when it can't.

The Photos menu keeps what's used every day at the top (Edit Metadata, Favorite, To AI, Find Duplicates) and
groups the rest the way the right-click menu does — Adjust ▸, Retouch ▸, Video ▸, CapCut ▸, AI ▸, Download ▸ —
so no menu is a screenful. Every command, wherever it lives, is also in **Edit ▸ Find a Command…** (⇧⌘P).

The keyboard shortcuts live here — one action per command — rather than on each pane, so a key is never
bound twice (two live shortcuts for one key make Qt fire neither). Return (open) and Space (Quick Look)
stay on the panes: they belong to the list you're typing in.

`install(window, sf)` takes the main window and the photo_browser module (passed in rather than imported:
run as a script, photo_browser is `__main__`, and importing it by name would load a second copy).
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence

import app_identity


def install(win, sf) -> None:
    bar = win.menuBar()
    pane = lambda: win.active_pane                      # noqa: E731 — read at the moment of use
    acts: list[QAction] = []

    def act(menu, text: str, slot, keys: str | list[str] | None = None, check=None, tip: str = "",
            role=QAction.MenuRole.NoRole) -> QAction:
        a = QAction(text, win)
        a.setMenuRole(role)        # NoRole: macOS doesn't move a command to the app menu because of its wording
        if isinstance(keys, list):
            a.setShortcuts([QKeySequence(k) for k in keys])
        elif keys:
            a.setShortcut(QKeySequence(keys))
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(tip)
        def run() -> None:
            """The command, if it can be run right now. The check is asked again here because a command is only
            greyed out while its menu is open (`rest`): from a keyboard shortcut this is the only check."""
            if callable(check):
                try:
                    if not check():
                        return
                except Exception:  # noqa: BLE001 — a check that fails doesn't block the command
                    pass
            slot()

        a.triggered.connect(lambda _=False: run())
        a.setData(check)
        menu.addAction(a)
        win.addAction(a)                                # its shortcut works wherever the window has focus
        acts.append(a)
        return a

    def refresh(menu) -> None:
        for a in menu.actions():
            check = a.data()
            if callable(check):
                try:
                    a.setEnabled(bool(check()))
                except Exception:  # noqa: BLE001 — a check that fails just leaves the command on
                    a.setEnabled(True)

    def rest(menu) -> None:
        """The menu has closed: every command enabled again. A disabled action's shortcut is dead, and a
        command greyed out when the menu was last opened (nothing selected then) must work once something is
        — ⌘⌫, F2, ⌘D, ⌘E… `run` above does the real check when it's pressed."""
        for a in menu.actions():
            if callable(a.data()):
                a.setEnabled(True)

    def sel() -> list[str]:
        try:
            return pane().selected_paths()
        except Exception:  # noqa: BLE001
            return []

    def real_folder() -> bool:
        p = pane()
        return not p.is_virtual and os.path.isdir(p.location)

    def folder_target() -> str | None:
        """The one folder selected, else the folder you're in."""
        s = sel()
        if len(s) == 1 and os.path.isdir(s[0]):
            return s[0]
        return pane().location if real_folder() else None

    def photos() -> list[str]:
        return [p for p in sel() if os.path.splitext(p)[1].lower() in sf.batch_crop.CROPPABLE]

    def editable() -> list[str]:
        """Selected photos and videos that can hold metadata, and selected folders (everything inside)."""
        return [p for p in sel() if os.path.isdir(p) or sf.metadata_edit.can_edit(p)]

    def watermarkable() -> list[str]:
        """Selected photos and folders (the photos inside)."""
        return [p for p in sel() if os.path.isdir(p) or os.path.splitext(p)[1].lower() in sf.batch_crop.CROPPABLE]

    def videos() -> list[str]:
        return [p for p in sel() if sf.kind_of(p) == "video"]

    def webp_targets() -> list[str]:
        """Selected WebPs, else selected folders, else the folder you're in."""
        s = sel()
        webps = [p for p in s if sf.webp_convert.is_webp(p) and not os.path.isdir(p)]
        return webps or [p for p in s if os.path.isdir(p)] or ([pane().location] if real_folder() else [])

    def sendable() -> list[str]:
        """Selected photos, videos and folders for CapCut — else the folder you're in."""
        s = [p for p in sel() if os.path.isdir(p) or sf.capcut.is_clip(p)]
        return s or ([pane().location] if real_folder() else [])

    def texts() -> list[str]:
        return [p for p in sel() if os.path.splitext(p)[1].lower() in (".txt", ".text", ".md", ".markdown", ".rtf")
                and not os.path.isdir(p)]

    def each(menu_title: str):
        m = bar.addMenu(menu_title)
        m.setToolTipsVisible(True)
        m.aboutToShow.connect(lambda m=m: refresh(m))
        m.aboutToHide.connect(lambda m=m: rest(m))
        return m

    def submenu(parent, title: str):
        """A submenu whose commands grey out like the top-level ones."""
        m = parent.addMenu(title)
        m.setToolTipsVisible(True)
        m.aboutToShow.connect(lambda m=m: refresh(m))
        m.aboutToHide.connect(lambda m=m: rest(m))
        return m

    # -- File
    f = each("File")
    act(f, "New Folder", lambda: pane().new_folder(), "Ctrl+Shift+N", real_folder)
    act(f, "New Reviews Folder…", lambda: pane().new_reviews_folder(), None, real_folder,
        "A folder that holds only highlight folders: every folder made in it shows as a large bubble — the iPhone's "
        "Reviews folder")
    act(f, "Open", lambda: pane().open_selected(), ["Ctrl+O", "Ctrl+Down"], lambda: bool(sel()))
    act(f, "Open With Default App", lambda: pane().open_external(), None,
        lambda: any(sf.kind_of(p) != "other" for p in sel()))
    act(f, "Quick Look", lambda: pane().quick_look(), None, lambda: bool(sel()) and sf.IS_MAC,
        "A quick look at the selection without opening it — press Space in the file list")
    act(f, "Show in Finder", lambda: sf.subprocess.Popen(["open", "-R", sel()[0]]) if sel() else None, None,
        lambda: bool(sel()) and sf.IS_MAC)
    act(f, "Rename…", lambda: pane().rename_item(sel()[0]) if len(sel()) == 1 else
        pane().rename_many(sel()) if sel() else None, "F2", lambda: bool(sel()),
        "A new name for the selected file or folder — or, with several selected, names for them all by a pattern "
        "(numbers, the capture date…). Tags, Favorites and the iPhone app's own metadata follow")
    act(f, "Rename Files…", lambda: pane().rename_many(sel() if len(sel()) > 1 else [folder_target()]), None,
        lambda: len(sel()) > 1 or folder_target() is not None,
        "The selected items — or every file in the selected folder, or this one — renamed by a pattern: 1, 2, 3… in "
        "the order they were taken, the capture date, text and a number…")
    act(f, "Rename as IMG_ and MOV_ by Date…", lambda: pane().rename_camera_style(folder_target()), None, folder_target,
        "Every photo in the selected folder (or this one) renamed IMG_0001, IMG_0002… and every video MOV_0001…, the "
        "oldest first by the date each was taken. Only the names change — what's inside each file, its dates, tags "
        "and Favorites stay as they are")
    act(f, "Duplicate", lambda: pane().duplicate_items(sel()), "Ctrl+D", lambda: any(os.path.isfile(p) for p in sel()),
        "A copy of each selected file beside it, with its tags and Favorites")
    act(f, "Remove Leading Spaces from Names…", lambda: pane().remove_leading_spaces(folder_target()), None,
        folder_target, "Every file and folder in the selected folder (or this one) whose name starts with a space "
        "gets the name without it")
    f.addSeparator()
    act(f, "Copy to the Other Side", lambda: win.transfer_selection(False), "Ctrl+Shift+C",
        lambda: not win.split or win.copy_btn.isEnabled())
    act(f, "Move to the Other Side", lambda: win.transfer_selection(True), "Ctrl+Shift+M",
        lambda: not win.split or win.move_btn.isEnabled())
    act(f, "AirDrop to iPhone…", lambda: pane().airdrop(sel()), None, lambda: bool(sel()) and sf.IS_MAC)
    act(f, "Receive from iPhone…", lambda: pane().receive_from_iphone(), "Ctrl+Shift+I", None,
        "Photos and videos AirDropped to this Mac (they land in Downloads), moved into the drive's “From iPhone” "
        "folder — each copy checked before its original goes")
    act(f, "Make Book PDF…", lambda: pane().make_book(texts()), None, lambda: bool(texts()),
        "The selected .txt / .md / .rtf typeset like a printed book (bookify) — a PDF beside it")
    f.addSeparator()
    act(f, "Clone Drive to a New SSD…", lambda: sf.open_clone(pane().location if real_folder() else "", win), None, None,
        "Everything on a drive copied to a new one — each file checked, dates, tags and the apps' hidden records "
        "kept — and the two drives compared afterwards. The old drive is only read.")
    f.addSeparator()
    act(f, "Move to Trash", lambda: pane().delete_selection(), "Ctrl+Backspace", lambda: bool(sel()))
    f.addSeparator()
    act(f, "Close Window", lambda: (sf.QApplication.activeWindow() or win).close(), "Ctrl+W")
    act(f, f"Quit {app_identity.APP_NAME}", win.close, "Ctrl+Q", role=QAction.MenuRole.QuitRole)

    # -- Edit
    e = each("Edit")
    undo = act(e, "Undo", win.undo_last, "Ctrl+Z", lambda: bool(win.undo.items),
               "Takes back the last rename, tag or Favorite / To AI change")
    e.aboutToShow.connect(lambda: undo.setText(f"Undo {win.undo.title()}" if win.undo.items else "Undo"))
    e.addSeparator()
    act(e, "Copy Name", lambda: pane().copy_names(sel()), "Ctrl+Shift+Alt+C", lambda: bool(sel()),
        "The selected items' names, on the clipboard")
    act(e, "Copy Path", lambda: pane().copy_names(sel(), full=True), "Ctrl+Alt+C", lambda: bool(sel()),
        "Where the selected items are, on the clipboard — one a line")
    act(e, "Select All", lambda: pane().view().selectAll(), "Ctrl+A")
    e.addSeparator()
    act(e, "Find", lambda: (pane().search.setFocus(Qt.FocusReason.ShortcutFocusReason), pane().search.selectAll()),
        "Ctrl+F")
    act(e, "Find a Command…", win.open_palette, "Ctrl+Shift+P", None,
        "Every command in these menus in one list — type a few letters of what you want")
    e.addSeparator()
    act(e, "Tags…", lambda: pane().edit_tags(), "Ctrl+T", lambda: bool(sel()))

    # -- View
    v = each("View")
    modes = QActionGroup(win)
    mode_acts = {}
    for key, label, keys in (("grid", "as Icons", "Ctrl+1"), ("list", "as List", "Ctrl+2"),
                             ("photos", "as Photo Grid", "Ctrl+3")):
        a = act(v, label, lambda key=key: pane().set_mode(key), keys)
        a.setCheckable(True)
        modes.addAction(a)
        mode_acts[key] = a
    v.aboutToShow.connect(lambda: mode_acts.get(pane().mode(), mode_acts["grid"]).setChecked(True))
    tight = act(v, "Tight Icons", lambda: pane().set_tight(not (pane().mode() == "grid" and pane().tight())), None,
                tip="Icon view as a true grid: every picture fills its square, edge to edge, names underneath "
                    "(the spacing slider all the way left)")
    tight.setCheckable(True)
    v.aboutToShow.connect(lambda: tight.setChecked(pane().mode() == "grid" and pane().tight()))

    act(v, "Cache All Thumbnails…", lambda: pane().cache_thumbnails(), None,
        tip="Every photo and video's thumbnail on this drive made now and kept on the Mac, so folders open with "
            "their pictures ready (the iPhone app's Cache All Thumbnails). A folder: right-click ▸ Cache "
            "Thumbnails…")
    act(v, "Use This View for Every Folder", lambda: pane().use_view_everywhere(), None,
        tip="Folders remember how they were last shown; this shows them all the way this one is")
    act(v, "Settings…", lambda: sf.open_settings(win), "Ctrl+,",
        tip="Sizes: make the text, the tiles or the whole interface larger or smaller",
        role=QAction.MenuRole.PreferencesRole)     # (macOS shows it in the app menu, where Settings belongs)
    theme = v.addMenu("Theme")
    theme_group = QActionGroup(win)
    theme_acts: list[tuple[QAction, object]] = []

    def theme_item(menu, label: str, look) -> QAction:
        a = QAction(label, win)
        a.setCheckable(True)
        a.triggered.connect(lambda _=False, look=look: sf.set_look(look))
        theme_group.addAction(a)
        menu.addAction(a)
        theme_acts.append((a, look))
        return a
    theme_item(theme, "Match macOS", None)
    theme.addSeparator()
    set_menus = []                                     # a submenu per set: forty themes are too many for one list
    for group_name, looks in sf.themes.groups():
        sub = theme.addMenu(group_name)
        set_menus.append((sub, group_name))
        for look in looks:
            theme_item(sub, look.name, look)
    mine_menu = theme.addMenu(sf.themes.MINE)
    mine_acts: list[QAction] = []
    theme.addSeparator()
    seasons = QAction("Follow the Seasons", win)
    seasons.setCheckable(True)
    seasons.setStatusTip("Through the holidays — Halloween, Thanksgiving, Christmas and the New Year — the window "
                         "wears that season's themes, a different one each day")
    seasons.setToolTip(seasons.statusTip())
    seasons.triggered.connect(lambda on: sf.set_seasonal(bool(on)))
    theme.addAction(seasons)
    surprise = QAction("Surprise Me", win)
    surprise.triggered.connect(lambda _=False: sf.set_look(sf.surprise_look()))
    theme.addAction(surprise)
    theme.addSeparator()
    custom = QAction("Choose or Customize…", win)
    custom.triggered.connect(lambda _=False: sf.open_themes(win))
    theme.addAction(custom)

    def tick_theme() -> None:
        now = sf.current_look()
        for a in mine_acts:                            # My Themes: whatever is saved now
            theme_group.removeAction(a)
            theme_acts[:] = [(x, look) for x, look in theme_acts if x is not a]
        mine_acts.clear()
        mine_menu.clear()
        for look in sf.my_themes():
            mine_acts.append(theme_item(mine_menu, look.name, look))
        mine_menu.setEnabled(bool(mine_acts))
        for a, look in theme_acts:
            a.setChecked((look is None and now is None) or (look is not None and now is not None and look.same_looks(now)))
        in_season = sf.themes.season(sf._today(), sf.december_wears())
        for sub, name in set_menus:                    # the set in season says so
            sub.setTitle(f"{name} — in season" if name in in_season else name)
        seasons.setChecked(sf.seasonal_on())
    theme.aboutToShow.connect(tick_theme)
    covers = act(v, "Folder Covers", lambda: pane().set_folder_covers(not pane().folder_covers), None,
                 tip="Folders show a picture — the cover chosen for them here or on the iPhone, else their first photo")
    covers.setCheckable(True)
    v.aboutToShow.connect(lambda: covers.setChecked(bool(pane().folder_covers)))
    v.addSeparator()
    split = act(v, "Split View", lambda: win.set_split(not win.split), "Ctrl+\\",
                tip="A second pane beside this one, with Move and Copy, for transfers")
    split.setCheckable(True)
    split.setChecked(win.split)
    act(v, "Swap Sides", lambda: win.swap_sides(), "Ctrl+Shift+\\", lambda: bool(win.split),
        tip="In Split View: what's on the left goes to the right, and what's on the right to the left")
    v.addSeparator()
    fhead = act(v, "Folder Header", lambda: pane().set_folder_header(not pane().header_on()), None, None,
                "A band across the top of a folder: its cover, name and counts, Play and Shuffle — coloured from the "
                "cover. Off puts the window back as it was without it")
    fhead.setCheckable(True)
    v.aboutToShow.connect(lambda: fhead.setChecked(pane().header_on()))
    bpage = act(v, "Browse Page When Searching", lambda: pane().set_browse_on(not pane().browse_on()), None, None,
                "Clicking into the empty search field shows tiles to browse by — Albums, highlights, media types, "
                "years, places, people, tags. Off: the search field is as it was")
    bpage.setCheckable(True)
    v.aboutToShow.connect(lambda: bpage.setChecked(pane().browse_on()))
    hls = act(v, "Show Highlights", lambda: pane().set_bubbles_on(not pane().bubbles_on()), None, None,
              "The round highlight folders above a folder's files — the iPhone app's bubbles")
    hls.setCheckable(True)
    v.aboutToShow.connect(lambda: hls.setChecked(pane().bubbles_on()))
    hlist = act(v, "Highlight Folders in the List Too", lambda: pane().set_bubbles_in_list(not pane().bubbles_in_list()),
                None, None, "Off: a highlight folder is shown as its bubble only, as on the iPhone. On: it's also "
                            "listed with the other folders (to drop files onto it, say)")
    hlist.setCheckable(True)
    v.aboutToShow.connect(lambda: hlist.setChecked(pane().bubbles_in_list()))
    vtop = act(v, "Videos at the Top", lambda: pane().set_videos_first(not pane().model.videos_first), None, real_folder,
               "In this folder: the videos first (after the folders), then the photos — remembered for the folder, "
               "and shown the same way on the iPhone")
    vtop.setCheckable(True)
    v.aboutToShow.connect(lambda: vtop.setChecked(bool(pane().model.videos_first)))
    gifs = act(v, "Animate GIF Covers", lambda: sf.cover_movies().set_on(not sf.cover_movies().on), None, None,
               "Folder covers that are GIFs play on their tiles — off: they show their first frame")
    gifs.setCheckable(True)
    v.aboutToShow.connect(lambda: gifs.setChecked(sf.cover_movies().on))
    nsize = act(v, "Show Size", lambda: pane().set_name_sizes(not pane().model.name_sizes), None, None,
                "Each folder's size right after its name — Ireland (2.1 GB)")
    nsize.setCheckable(True)
    v.aboutToShow.connect(lambda: nsize.setChecked(bool(pane().model.name_sizes)))
    sort = v.addMenu("Sort By")
    sort_group = QActionGroup(win)
    sort_acts = {}
    for key, label in sf.SORT_KEYS:
        a = QAction(label, win)
        a.setCheckable(True)
        a.triggered.connect(lambda _=False, key=key: pane().choose_sort(key))
        sort_group.addAction(a)
        sort.addAction(a)
        sort_acts[key] = a
    sort.addSeparator()
    order_group = QActionGroup(win)                    # the same two as the header's Sort button
    order_acts = {}
    for label, order in (("Ascending", sf.Qt.SortOrder.AscendingOrder), ("Descending", sf.Qt.SortOrder.DescendingOrder)):
        a = QAction(label, win)
        a.setCheckable(True)
        a.triggered.connect(lambda _=False, order=order: pane().set_sort(pane().current_sort()[0], order))
        order_group.addAction(a)
        sort.addAction(a)
        order_acts[order] = a
    sort.addSeparator()
    sizes = QAction("Calculate Folder Sizes", win)
    sizes.setCheckable(True)
    sizes.setToolTip("Add up what each folder holds (in the background) — shown in the Size column, used by the "
                     "size sort and the size filter")
    sizes.triggered.connect(lambda on: pane().set_show_sizes(bool(on)))
    sort.addAction(sizes)

    def tick_sort() -> None:
        key, order = pane().current_sort()
        sort_acts.get(key, sort_acts["name"]).setChecked(True)
        order_acts[order].setChecked(True)
        sizes.setChecked(bool(pane().model.show_sizes))
    sort.aboutToShow.connect(tick_sort)
    hidden = act(v, "Show Hidden Files", lambda: win.set_show_hidden(not win.show_hidden), "Ctrl+Shift+.", None,
                 "Files and folders whose names start with a dot — the apps' own records on the drive among them")
    hidden.setCheckable(True)
    v.aboutToShow.connect(lambda: hidden.setChecked(bool(win.show_hidden)))
    app_hidden = act(v, "Show Hidden Items", lambda: win.set_show_app_hidden(not win.show_app_hidden), None, None,
                     "Items hidden from Photo Browser (right-click ▸ Hide from Photo Browser, or Hide in Find "
                     "Duplicates) listed again — they're still on the drive either way")
    app_hidden.setCheckable(True)
    v.aboutToShow.connect(lambda: app_hidden.setChecked(bool(win.show_app_hidden)))
    live_videos = act(v, "Show Live Photo Videos", lambda: win.set_show_live_videos(not win.show_live_videos), None, None,
                      "A Live Photo is one item — its photo, with the LIVE mark. This lists its movie beside it as well")
    live_videos.setCheckable(True)
    v.aboutToShow.connect(lambda: live_videos.setChecked(bool(win.show_live_videos)))
    act(v, "Refresh", lambda: pane().refresh(), "Ctrl+R", None, "Reads this folder — or runs this search — again")
    v.addSeparator()
    act(v, "Bigger Thumbnails", lambda: pane().slider.setValue(min(320, pane().slider.value() + 24)), "Ctrl+=")
    act(v, "Smaller Thumbnails", lambda: pane().slider.setValue(max(48, pane().slider.value() - 24)), "Ctrl+-")

    # -- Go
    g = each("Go")
    act(g, "Back", lambda: pane().go_back(), "Ctrl+[")
    act(g, "Forward", lambda: pane().go_forward(), "Ctrl+]")
    act(g, "Enclosing Folder", lambda: pane().go_up(), "Ctrl+Up", real_folder)
    act(g, "Go to Folder…", lambda: pane().go_to_folder(), "Ctrl+Shift+G", None,
        "Type or paste a path — ~/Pictures, /Volumes/…")
    act(g, "Browse…", lambda: (pane().show_browse(force=True), pane().search.setFocus(Qt.FocusReason.OtherFocusReason)), "Ctrl+Alt+B", None,
        "Tiles for the drive: Albums, the highlight folders, media types, years, places, people and tags — each a "
        "search over the whole drive")
    g.addSeparator()
    home = Path.home()
    act(g, "Home", lambda: pane().go(str(home)), "Ctrl+Shift+H")
    act(g, "Desktop", lambda: pane().go(str(home / "Desktop")), "Ctrl+Shift+D")
    act(g, "Downloads", lambda: pane().go(str(home / "Downloads")), "Ctrl+Alt+L")
    act(g, "Pictures", lambda: pane().go(str(home / "Pictures")))
    act(g, "Places…", lambda: pane().open_places(), "Ctrl+Shift+L", None,
        "Where your photos and videos were taken: a list by country and town, and a map")
    act(g, "Folder Birthdays…", lambda: pane().open_birthdays(), None, None,
        "Folders with a birthday — their photos and videos show an Age; shared with the iPhone app")
    act(g, "People…", lambda: pane().open_people(), "Ctrl+Shift+E", None,
        "The people in your photos, grouped by face on this Mac and named by you")
    act(g, "All Videos", lambda: win._navigate(sf.VIDEOS))
    act(g, "Empty Folders", lambda: win._navigate(sf.EMPTY))
    act(g, "Favorites", lambda: win._navigate(sf.LABEL + "favorite"))
    act(g, "To AI", lambda: win._navigate(sf.LABEL + "ai"))
    recent = g.addMenu("Recent Folders")
    recent.setToolTipsVisible(True)

    def fill_recent() -> None:
        recent.clear()
        paths = [p for p in sf.recent_folders() if p != pane().location]
        for name, path in zip(sf.recent_folder_names(paths), paths):
            a = recent.addAction(name, lambda path=path: pane().go(path))
            a.setToolTip(path)
        if not paths:
            recent.addAction("No recent folders").setEnabled(False)
        else:
            recent.addSeparator()
            recent.addAction("Clear Menu", sf.clear_recent_folders)
    recent.aboutToShow.connect(fill_recent)
    drives = g.addMenu("Drives")

    def fill_drives() -> None:
        drives.clear()
        vols = sf.external_volumes()
        if not vols:
            a = drives.addAction("No drive connected")
            a.setEnabled(False)
        for vol in vols:
            drives.addAction(vol.name, lambda vol=vol: pane().go(str(vol)))
        drives.addSeparator()
        on = str(win.settings.value("launch/drive", "true")) == "true"
        a = drives.addAction(f"Open on {sf.LAUNCH_DRIVE} at Launch",
                             lambda: win.settings.setValue("launch/drive", "false" if on else "true"))
        a.setCheckable(True)
        a.setChecked(on)
        a.setToolTip(f"When “{sf.LAUNCH_DRIVE}” is plugged in, the app opens on it — not on the last folder")
    drives.setToolTipsVisible(True)
    drives.aboutToShow.connect(fill_drives)

    # -- Photos: the tools
    t = each("Photos")
    act(t, "Edit Metadata…", lambda: pane().edit_metadata(editable()) if editable() else None, "Ctrl+I",
        lambda: bool(editable()),
        "Capture date, location, caption, keywords, camera and any other tag — of everything selected")
    dated = lambda: sel() or ([pane().location] if os.path.isdir(pane().location or "") else [])   # noqa: E731
    act(t, "Set Dates from File Names…", lambda: pane().dates_from_names(dated()) if dated() else None, None,
        lambda: bool(dated()),
        "Each photo and video gets the date in its name (name_2026_11_16_… and the usual camera names) as its own "
        "date — the selection, or everything in the folder shown")
    act(t, "Restore Capture Dates…", lambda: pane().dates_from_names(dated(), restore=True) if dated() else None,
        None, lambda: bool(dated()),
        "The iPhone app's: each file's date back from its name, else from the date inside it — for files a copy "
        "or an import stamped with “now”")
    fav = act(t, "Favorite", lambda: pane().toggle_label("favorite"), "Ctrl+Shift+F", lambda: bool(sel()),
              "Favorite the selection (or unfavorite it, when it all is) — the iPhone app's Favorites")
    to_delete = act(t, "To Delete", lambda: pane().toggle_to_delete(), "Ctrl+Shift+X", lambda: bool(sel()),
                    "Tag the selection “to-delete”, to go through later (or take it off, when it all has it) — "
                    "nothing is deleted")
    to_ai = act(t, "To AI", lambda: pane().toggle_label("ai"), "Ctrl+Shift+A", lambda: bool(sel()),
                "Mark the selection To AI (or take it off) — the iPhone app's To AI")
    act(t, "Hide from Photo Browser", lambda: pane().toggle_app_hidden(), "Ctrl+Shift+J", lambda: bool(sel()),
        "Keep the selection on the drive but out of sight here (or show it again, when it's all hidden) — "
        "sidebar ▸ Hidden Items lists what's hidden")

    not_her = act(t, "Not Her — Remove and Remember…", lambda: pane().not_her(sel()), None,
                  lambda: pane().person_of(sel()) is not None,
                  "For photos in a folder named for someone (a player's): to the Trash, her tag off them and off "
                  "their copies, and remembered as not her — identifying players or jersey numbers, and "
                  "downloading, won't bring them back as hers")

    def label_titles() -> None:
        """Favorite / Unfavorite and To AI / Remove To AI, as the right-click menu says them."""
        s, store = sel(), sf.tag_store()
        try:
            every = lambda label: bool(s) and all(label in store.labels(p, fresh=False) for p in s)   # noqa: E731
            fav.setText("Unfavorite" if every("favorite") else "Favorite")
            to_delete.setText("Not To Delete" if sf.Pane._all_to_delete(s) else "To Delete")
            to_ai.setText("Remove To AI" if every("ai") else "To AI")
            who = pane().person_of(s)
            not_her.setText(f"Not {who.first} — Remove and Remember…" if who else "Not Her — Remove and Remember…")
        except Exception:  # noqa: BLE001 — the titles are a nicety
            pass
    t.aboutToShow.connect(label_titles)
    t.addSeparator()

    def dup_target():
        """Several folders selected: all of them, looked at as one; else the folder selected or shown."""
        s = sel()
        if len(s) > 1 and all(os.path.isdir(p) for p in s):
            return s
        return folder_target()
    def cover_source():
        s = sel()
        return s[0] if len(s) == 1 and not os.path.isdir(s[0]) and sf.kind_of(s[0]) != "other" else None
    act(t, "Folder Info…", lambda: pane().folder_info(folder_target()), "Ctrl+Alt+I",
        lambda: folder_target() is not None,
        "The folder's Instagram, TikTok, Facebook, SimpCity and LinkedIn links and a note — filled in from the "
        "downloads where they're known; shared with the iPhone")
    act(t, "Use as Album Cover", lambda: pane().set_cover(os.path.dirname(cover_source()), cover_source()), None,
        cover_source, "The selected photo or video as the cover of the folder it's in — here and on the iPhone")
    def one_folder():
        s = sel()
        return s[0] if len(s) == 1 and os.path.isdir(s[0]) else None

    def has_cover() -> bool:
        import folder_covers
        return one_folder() is not None and folder_covers.default(win.settings).cover(one_folder()) is not None
    def folders_only():
        s = sel()
        return s if s and all(os.path.isdir(p) for p in s) else []
    act(t, "Turn into Album Highlights", lambda: pane().set_highlights(folders_only(), True), None,
        lambda: bool(pane().highlightable(folders_only(), True)),
        "The selected folder — or every one of several — shown as a bubble above its folder's files, here and on "
        "the iPhone")
    act(t, "Remove from Highlights", lambda: pane().set_highlights(folders_only(), False), None,
        lambda: bool(pane().highlightable(folders_only(), False)),
        "The selected album highlights are plain folders again")
    act(t, "Reviews Folder (On / Off)", lambda: pane().set_reviews(one_folder(), not pane().is_reviews(one_folder())), None,
        one_folder, "Every folder inside the selected folder shown as a large highlight, and nothing else")
    act(t, "Choose Folder Cover…", lambda: pane().choose_cover(one_folder()), None, one_folder,
        "A picture of your choosing as the selected folder's cover — here and on the iPhone")
    act(t, "Remove Folder Cover", lambda: pane().remove_cover(one_folder()), None, has_cover,
        "Back to the folder's first photo as its cover")
    act(t, "Remove All Tags…", lambda: pane().clear_tags(sel()), None, lambda: bool(sel()),
        "Every tag off the selected items (asked first)")
    act(t, "Find People…", lambda: pane().open_people(folder_target()), None, folder_target,
        "Finds the faces in the photos of the selected folder (or this one) and groups them into people — on this "
        "Mac; you give the names")
    act(t, "Randomized Clean Up…", lambda: pane().clean_up(folder_target()), "Ctrl+Shift+U", folder_target,
        "This folder's photos and videos one at a time, in shuffled order: Delete, Keep or Favorite each — the "
        "iPhone app's Randomized Clean Up. Nothing is deleted until you finish and say so")
    act(t, "Find Duplicates…", lambda: pane().find_duplicates(dup_target()), None, dup_target,
        "Likely copies in the selected folder or folders (or this one)")
    act(t, "Find Duplicate PNGs…", lambda: pane().find_duplicate_pngs(dup_target()), None, dup_target,
        "PNGs that the folder also has as a JPEG, HEIC or RAW photo — the ones you confirm are moved into a "
        "“Duplicate PNGs” folder beside them")
    act(t, "Find iOS Errors…", lambda: pane().find_ios_errors(folder_target()), None, folder_target,
        "Photos that are only iOS's stand-in — “iOS cannot supply the full resolution image” on a black band — "
        "found in this folder and the folders inside, and moved into an “iOS Errors” folder (Undo puts them back)")
    act(t, "Find RAW Photos", lambda: pane().find_raw(dup_target()), None, dup_target,
        "Every RAW photo — DNG, ProRAW and cameras' own — in the selected folder or folders (or this one) and "
        "the folders inside, listed together")
    act(t, "Find Screenshots", lambda: pane().find_screenshots(dup_target()), None, dup_target,
        "Every screenshot — an iPhone's, an iPad's or a Mac's — in the selected folder or folders (or this one) "
        "and the folders inside, listed together")
    act(t, "Read Locations and Street Names…", lambda: pane().read_streets(folder_target()), None, folder_target,
        "Where the photos and videos in the selected folder (or this one) were taken, read from the files — and, "
        "if you ask, each spot's street, neighbourhood and landmarks — so the search finds them: “paris”, "
        "“abbey road”, street:rivoli")
    act(t, "Smart Merge Across the Drive…", lambda: pane().content_merge(), None, lambda: bool(pane().merge_root()),
        "Folders anywhere on the drive that hold the same photos and videos — each group merged into the folder "
        "you choose (one is recommended); copies already there go to the Trash, with Undo")
    act(t, "Smart Merge Folders Inside…", lambda: pane().content_merge(folder_target()), None, folder_target,
        "The same, among the folders inside the selected folder (or this one)")
    act(t, "Identify Players…", lambda: pane().find_players(folder_target()), None, folder_target,
        "Who on the Nebraska volleyball roster (2023 on) is in each photo of this folder — from captions, faces and "
        "jersey numbers, each with a confidence; you check the unsure ones, then tag every player's photos")
    act(t, "Identify Outfits…", lambda: pane().identify_outfits(folder_target()), None, folder_target,
        "Which photos and videos in this folder show Taylor Swift's Lover, Midnights or Reputation bodysuits — read "
        "from the pictures, each with a confidence; you say Yes or No, then tag them (Lover Bodysuit, The Eras Tour…)")
    act(t, "Find Jersey Number…", lambda: pane().find_jersey(folder_target()), None, folder_target,
        "The photos in this folder of someone wearing a number (27 to start) — found from the captions and read in the "
        "pictures, each with a confidence; you check the unsure ones, then tag them all #27")
    t.addSeparator()

    act(t, "Edit Photo…", lambda: pane().edit_photo(photos()[0]) if len(photos()) == 1 else None, "Ctrl+E",
        lambda: len(photos()) == 1,
        "The photo editor: filters, adjustments, crop, retouch, face, text and frames — saved as new, over the "
        "original, or saved and upscaled")
    act(t, "Paste Edits…", lambda: pane().paste_edits(photos()), None, lambda: bool(photos()),
        "The edit copied in the photo editor (Edits ▾ ▸ Copy Edits), on every selected photo")
    act(t, "Make Collage…", lambda: pane().make_collage(photos()), None, lambda: 2 <= len(photos()) <= 9,
        "The two to nine selected photos on one picture — dozens of layouts, shapes and sizes")
    live = submenu(t, "Live Photo")
    act(live, "Make Live Photo", lambda: pane().make_live_photo(*pane().live_pair(sel())) if pane().live_pair(sel()) else None,
        None, lambda: pane().live_pair(sel()) is not None,
        "Select one photo and one video: the video becomes the photo's Live Photo movie, as on an iPhone. The "
        "video as it was is kept, hidden — nothing is deleted")
    act(live, "Separate Live Photo", lambda: pane().separate_live([p for p in sel() if sf.live_motion_of(p)]), None,
        lambda: any(sf.LIVE is not None and sf.LIVE.motion(p) for p in sel()),
        "The selected Live Photos become a photo and a video again")
    act(live, "Find Live Photos…", lambda: pane().find_live_photos(folder_target()), None, folder_target,
        "Photos and videos in this folder that share a name (IMG_1234.jpeg + IMG_1234.mov), side by side — tick the "
        "ones that are the same moment and make them all into Live Photos")
    adjust = submenu(t, "Adjust")
    act(adjust, "Crop…", lambda: pane().crop_photos(photos()), None, lambda: bool(photos()),
        "One crop, drawn once, on every selected photo")

    def screenshots() -> list[str]:
        """What Crop Out Screenshot Bars looks through: the selected photos and folders, else the folder shown."""
        chosen = [p for p in sel() if os.path.isdir(p) or os.path.splitext(p)[1].lower() in sf.batch_crop.CROPPABLE]
        return chosen or ([folder_target()] if folder_target() else [])
    act(adjust, "Crop Out Screenshot Bars…", lambda: pane().crop_screenshots(screenshots()), None,
        lambda: bool(screenshots()),
        "Screenshots of photos and stories: the picture inside each found by itself, and the black bars round it "
        "cropped off — for the selected photos, or every photo in a folder. Each crop is shown before anything is "
        "written")
    for label, quarters in (("Rotate Left", 3), ("Rotate Right", 1), ("Rotate 180°", 2)):
        act(adjust, label, lambda quarters=quarters: pane().rotate_items(sel(), quarters), None,
            lambda: bool(photos() or videos()), "The selected photos and videos turned in place")
    adjust.addSeparator()
    act(adjust, "Convert WebP to JPEG…", lambda: pane().convert_webp(webp_targets()), None, lambda: bool(webp_targets()),
        "Every WebP selected (or in the selected folder, or this one) as a full-resolution, quality-95 JPEG")

    retouch = submenu(t, "Retouch")
    act(retouch, "AI Upscale 2×…", lambda: pane().ai_upscale(photos()), None, lambda: bool(photos()),
        "The selected photos at twice the size, with Real-ESRGAN on this Mac")
    act(retouch, "Restore and Upscale to PNG…", lambda: pane().restore_upscale(watermarkable()), None,
        lambda: bool(watermarkable()),
        "Small, compressed photos cleaned and enlarged without the AI look, each saved as a PNG with its metadata")
    act(retouch, "Erase Area…", lambda: pane().erase_area(photos()), None, lambda: bool(photos()),
        "Boxes drawn over a stamp or mark on one photo, erased from every selected one")
    act(retouch, "Remove Watermark…", lambda: pane().remove_watermark(watermarkable()), None,
        lambda: bool(watermarkable()),
        "Your own see-through watermark, learned once and taken out of every selected photo (or every photo inside "
        "the selected folders)")
    act(retouch, "Remove Objects…", lambda: pane().remove_objects(photos()[0]) if len(photos()) == 1 else None, None,
        lambda: len(photos()) == 1, "Draw round anything in the photo and it's gone — filled in from the photo itself")
    act(retouch, "Reframe…", lambda: pane().reframe(photos()[0]) if len(photos()) == 1 else None, None,
        lambda: len(photos()) == 1, "Move the point of view a little after the photo was taken — what the camera "
        "never saw is filled in from the photo itself")

    video = submenu(t, "Video")
    act(video, "Stitch Videos…", lambda: pane().stitch_videos(videos()), None, lambda: len(videos()) >= 2,
        "The selected videos joined into one, in the order you choose — it takes the oldest clip's date, the place "
        "and every clip's tags")
    act(video, "Export All Frames…", lambda: pane().export_frames(videos()), None, lambda: bool(videos()),
        "Every frame of the selected videos as pictures, in a folder beside them")
    act(video, "Clip Video…", lambda: pane().clip_video(videos()[0]), None, lambda: len(videos()) == 1,
        "A stretch of the selected video as a new video beside it — cropped as you draw, at the size and frame rate "
        "you choose, with stickers on it")
    act(video, "Create GIF Cover…", lambda: pane().gif_cover(videos()[0]), None, lambda: len(videos()) == 1,
        "A few seconds of the selected video as the moving cover of the folder it's in — here and on the iPhone")
    act(video, "Choose Video Cover…", lambda: pane().choose_video_cover(videos()[0]), None,
        lambda: len(videos()) == 1,
        "A picture as what the selected video's tile shows — its own cover, apart from the folder's (here and on "
        "the iPhone). For a frame of the video: open it, pause there, ⋯ ▸ Use as Video Cover")
    act(video, "Use Photo as the Video's Cover", lambda: pane().set_video_cover(*pane().cover_pair(sel())), None,
        lambda: pane().cover_pair(sel()) is not None,
        "With one video and one photo selected: the photo becomes what the video shows")
    act(video, "Use First Frame as Video Cover", lambda: pane().video_cover_first_frame(videos()[0]), None,
        lambda: len(videos()) == 1, "The selected video shown by its very first frame")
    act(video, "Remove Video Cover", lambda: pane().remove_video_cover(videos()[0]), None,
        lambda: len(videos()) == 1 and pane().has_video_cover(videos()[0]),
        "The selected video shows a frame of itself again")
    act(video, "Upscale Video…", lambda: pane().upscale_videos(videos()), None, lambda: bool(videos()),
        "The selected videos upscaled to 1080p or 4K — replaced, or saved as new videos beside them")

    cc = submenu(t, "CapCut")
    act(cc, "Send to CapCut", lambda: pane().send_to_capcut(sendable()), "Ctrl+Shift+K", lambda: bool(sendable()),
        "Opens CapCut with the selected clips (or this folder's) beside it, in order, to drag in — and brings "
        "CapCut's exports back")
    act(cc, "Import from CapCut…", lambda: pane().import_from_capcut(folder_target()), None, None,
        "CapCut's finished videos, onto the drive — into this folder, or back where their clips came from")

    ai = submenu(t, "AI")
    act(ai, "Edit with AI…", lambda: pane().ai_edit(photos()), None, lambda: bool(photos()),
        "The selected photo — or every selected photo, with the same prompt, the results back together")
    act(ai, "Create with AI…", lambda: pane().ai_create(folder_target()), None, folder_target,
        "A new picture from a prompt, saved into this folder's “AI” folder")
    act(ai, "Astria.ai Browser…", lambda: pane().astria_browser(folder_target() or str(home / "Pictures")), None, None,
        "Everything made on Astria: browse, search, download")
    ai.addSeparator()
    act(ai, "Make AI Model…", lambda: pane().make_ai_model(
        photos() if len(photos()) >= 5 else ([folder_target()] if folder_target() else photos())),
        None, lambda: len(photos()) >= 5 or bool(folder_target()),
        "A person, pet, object or style from 5–500 photos: the best varied ones are kept, and pictures of it can be "
        "made on this Mac or with Seedream and Nano Banana")
    act(ai, "AI Models…", lambda: pane().open_ai_models(), None, None, "The models made so far, and pictures from them")

    dl = submenu(t, "Download")
    act(dl, "Download from a Link…", lambda: sf.open_link_download(folder_target(), win), None, folder_target,
        "Any link — bunkr, gofile, pixeldrain, cyberdrop, filester, fileditch, turbo, goonbox, pixhost, a file or a "
        "page: every file behind it listed, the ticked ones downloaded here with their own names and dates")
    dl.addSeparator()
    act(dl, "Download from SimpCity…", lambda: sf.open_simpcity(folder_target(), win), None, folder_target)
    act(dl, "Get Reaction Scores and Tags…", lambda: sf.open_simpcity(sf.simpcity_scores_folder(folder_target()), win,
                                                            scores_only=True), None,
        lambda: folder_target() is not None and sf.simpcity_scores_folder(folder_target()) is not None)
    act(dl, "SimpCity Threads…", lambda: pane().open_simpcity_threads(), None, None,
        "Every person's folder and its SimpCity thread — the list kept on the drive (the iPhone app reads and adds "
        "to the same one) and on this Mac: download from one, add one, or find the folders downloaded before")
    act(dl, "Download Instagram Profile…", lambda: sf.open_social("instagram", folder_target(), win), None,
        folder_target)
    act(dl, "Download Facebook Profile…", lambda: sf.open_social("facebook", folder_target(), win), None,
        folder_target)
    act(dl, "Download Threads Profile…", lambda: sf.open_threads(folder_target(), win), None, folder_target,
        "Every photo and video a Threads profile posted, into its own folder here — read from the profile's page "
        "in a browser you sign in to")
    act(dl, "Download TikTok Profile…", lambda: sf.open_tiktok(folder_target(), win), None, folder_target,
        "A TikTok profile's videos, watermark-free, into its @handle folder (the iPhone app's) — with every "
        "video's like count read again")
    act(dl, "Download from Fanfix…", lambda: sf.open_fanfix(folder_target(), win), None, folder_target,
        "Your purchased content from Fanfix creators, into a folder for each creator")
    act(dl, "Download from WeAreHairy…", lambda: sf.open_wearehairy(folder_target(), win), None, folder_target,
        "A model's photo sets and movies from your own WeAreHairy membership, into this folder")
    act(dl, "Download from HotWifeRio…", lambda: sf.open_hotwiferio(folder_target(), win), None, folder_target,
        "Videos (the best quality offered) and photo sets (zips unpacked) from your own HotWifeRio membership, "
        "with each update's date, caption and tags")
    act(dl, "Download from Depop…", lambda: sf.open_depop(folder_target(), win), None, folder_target,
        "A Depop shop's photos: pick the ones you want and they come down at their largest — upscaled 2× too, if "
        "you like")
    act(dl, "Download from Google Drive…", lambda: sf.open_gdrive(folder_target(), win), None, folder_target,
        "Files and whole folders from your Google Drive — or from pasted links — into this folder, exactly as "
        "they are in Drive and with their dates")
    passes_act = act(dl, sf.passes_label(folder_target()) if folder_target() else "Download Passes…",
                     lambda: sf.open_passes(folder_target(), win), None, folder_target)
    dl.aboutToShow.connect(lambda: passes_act.setText(          # (named for the folder it would act on *now*)
        sf.passes_label(folder_target()) if folder_target() else "Download Passes…"))
    dl.addSeparator()
    act(dl, "Browse taylorpictures.net…", lambda: pane().open_taylor(folder_target()), None, None,
        "Albums go to “Taylor Swift” at the top of the drive, wherever you are")
    act(dl, "Download Nebraska Volleyball Photos…",
        lambda: sf.open_nebraska_volleyball(folder_target() or pane().location, win), None, None,
        "Every Nebraska volleyball gallery on the app's list, 2023–2026 — each photo at its highest resolution "
        "into “Nebraska Volleyball” at the top of the drive, tagged “volleyball”")
    act(dl, "Download Caitlin Clark Photos…",
        lambda: sf.open_caitlin_clark(folder_target() or pane().location, win), None, None,
        "Caitlin Clark galleries confirmed to hold high-res photos of her — Iowa 2020–2024, the Fever, Team USA, off "
        "the court — each photo at its "
        "highest resolution into “Caitlin Clark” at the top of the drive, tagged “caitlin clark”")

    # -- Window
    w = each("Window")
    act(w, "Minimize", win.showMinimized, "Ctrl+M")
    act(w, "Zoom", lambda: win.showNormal() if win.isMaximized() else win.showMaximized())
    w.addSeparator()
    act(w, "Bring All to Front", sf.raise_all_windows, None, None,
        f"Every {app_identity.APP_NAME} window in front of other apps' windows — what a click on the Dock icon does")
    w.addSeparator()
    act(w, app_identity.APP_NAME, lambda: (win.showNormal() if win.isMinimized() else None, win.raise_(),
                                   win.activateWindow()))
    others = []

    def fill_windows() -> None:
        """Every other window that's open — viewers, Edit with AI, downloaders, minimized ones too."""
        for a in others:
            w.removeAction(a)
        others.clear()
        seen = [win]
        for x in list(sf._VIEWERS) + list(sf.QApplication.topLevelWidgets()):
            try:
                if x in seen or not x.isWindow() or not (x.isVisible() or x.isMinimized()):
                    continue
                if x.windowType() in (sf.Qt.WindowType.Popup, sf.Qt.WindowType.ToolTip, sf.Qt.WindowType.SplashScreen):
                    continue
                title = x.windowTitle()
            except RuntimeError:
                continue
            seen.append(x)
            if not title:
                continue
            a = QAction(title, win)
            a.triggered.connect(lambda _=False, x=x: (x.showNormal(), x.raise_(), x.activateWindow()))
            w.addAction(a)
            others.append(a)
    w.aboutToShow.connect(fill_windows)

    # -- Help
    h = each("Help")
    act(h, f"{app_identity.APP_NAME} Help", lambda: win.open_help(0), "Ctrl+?", None,
        "The guide to everything the app does, with a search field")
    act(h, "Keyboard Shortcuts", lambda: win.open_help(1), None, None, "Every command that has a key")
    act(h, "Find a Command…", win.open_palette, None, None, "⇧⌘P — type a few letters of what you want")
    h.addSeparator()
    act(h, "Welcome…", lambda: win.show_welcome(), None, None, "The few lines shown on the first launch")
    act(h, f"About {app_identity.APP_NAME}", win.about, None, None, "", QAction.MenuRole.AboutRole)
    win.menu_actions = {a.text(): a for a in acts}
