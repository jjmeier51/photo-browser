#!/bin/sh
# Build "Photo Browser for Mac.app" and put it in /Applications.
#
#   sh mac/build_app.sh              # build and install
#   sh mac/build_app.sh --no-install # just build, into mac/dist/
#
# Uses mac/.venv (the same one "Photo Browser for Mac.command" makes), adding PyInstaller to it; turns
# photo_browser_icon.png into the app icon; bundles the drive tools (relocate_folders.py, exfat_inspect.py,
# spare_folders.py) into the app's Contents/Resources so the "make spare folders" command Photo Browser for Mac
# shows works without the repo, plus airdrop_to_iphone.py and airdrop_helper.swift for "AirDrop to
# iPhone…", thumb_helper.swift for video thumbnails, geocode_helper.swift for the Location filter,
# pdf_helper.swift for the PDF viewer's Optimize buttons and viewer_surface.swift for the viewer's
# QuickTime-style video and HDR photos (all compiled on first use with Xcode's swiftc — the app is
# signed without the hardened runtime, so it can load the viewer's library); adds the privacy strings macOS
# shows when the app first opens Desktop,
# Documents, Downloads or an external drive; signs the app ad hoc (so those permissions stick) and
# copies it to /Applications, or ~/Applications when /Applications isn't writable.
#
# The app is a snapshot of the code — run this again after every "git pull". Settings, the staging
# folder and the transfer journal are shared with "Photo Browser for Mac.command".
#
# The app was called "Safe Finder" until November 2026. Installing this build takes that app's place: the old
# "Safe Finder.app" beside it is removed (it would otherwise keep its own, now stale, copy of the code), and the
# new app picks up its settings, tags, AI models, saved logins and Astria key by itself (mac/app_identity.py).
# macOS asks once more about Desktop / Documents / Downloads / external drives — it sees a new app.
set -eu
cd "$(dirname "$0")"

if [ "$(uname)" != "Darwin" ]; then
  echo "This builds a Mac app — run it on the Mac."; exit 1
fi
INSTALL=1
[ "${1:-}" = "--no-install" ] && INSTALL=0

# 1. The virtual environment, with PyInstaller — and everything in requirements.txt, every build (a no-op when it's
#    all there). Only checking for PySide6 once let an existing .venv miss what was added later: the app was built
#    without ReportLab, and Make Book PDF in it couldn't work.
if [ ! -x .venv/bin/python ]; then
  echo "Setting up mac/.venv (once) …"
  python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
fi
.venv/bin/pip install --quiet -r requirements.txt || echo "Warning: not everything in requirements.txt installed (offline?) — see above."
if ! .venv/bin/python -c "import reportlab, pyphen" 2>/dev/null; then
  echo "Warning: ReportLab / pyphen aren't in mac/.venv, so this build can't make books itself — its Make Book PDF"
  echo "         window will offer to install them. To build them in:  mac/.venv/bin/pip install reportlab pyphen"
fi
.venv/bin/python -c "import PyInstaller" 2>/dev/null || .venv/bin/pip install --quiet pyinstaller

# 2. The icon: one .icns from the 1024-px PNG.
rm -rf build/PhotoBrowser.iconset build/PhotoBrowser.icns
mkdir -p build/PhotoBrowser.iconset
for size in 16 32 128 256 512; do
  double=$((size * 2))
  sips -z "$size" "$size" photo_browser_icon.png --out "build/PhotoBrowser.iconset/icon_${size}x${size}.png" >/dev/null
  sips -z "$double" "$double" photo_browser_icon.png --out "build/PhotoBrowser.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns build/PhotoBrowser.iconset -o build/PhotoBrowser.icns

# 3. The bundle.
VERSION="$(date +%Y.%m.%d)"
if command -v git >/dev/null 2>&1 && git rev-parse --short HEAD >/dev/null 2>&1; then
  VERSION="$VERSION ($(git rev-parse --short HEAD))"
fi
echo "Building Photo Browser for Mac.app $VERSION …"
rm -rf "dist/Photo Browser for Mac" "dist/Photo Browser for Mac.app"
.venv/bin/pyinstaller --noconfirm --clean --log-level WARN \
  --windowed --name "Photo Browser for Mac" \
  --icon "$PWD/build/PhotoBrowser.icns" \
  --osx-bundle-identifier com.photobrowser.mac \
  --collect-all pywidevine \
  --collect-all yt_dlp \
  --collect-all reportlab \
  --collect-all onnxruntime \
  --collect-data pyphen \
  --add-data "$PWD/../PhotoBrowser/Stickers:stickers" \
  --add-data "$PWD/../PhotoBrowser/Fonts:fonts" \
  --add-data "$PWD/relocate_folders.py:." \
  --add-data "$PWD/exfat_inspect.py:." \
  --add-data "$PWD/spare_folders.py:." \
  --add-data "$PWD/airdrop_to_iphone.py:." \
  --add-data "$PWD/airdrop_helper.swift:." \
  --add-data "$PWD/thumb_helper.swift:." \
  --add-data "$PWD/video_helper.swift:." \
  --add-data "$PWD/viewer_surface.swift:." \
  --add-data "$PWD/geocode_helper.swift:." \
  --add-data "$PWD/pdf_helper.swift:." \
  --add-data "$PWD/live_helper.swift:." \
  --add-data "$PWD/gainmap_helper.swift:." \
  --add-data "$PWD/stitch_helper.swift:." \
  --add-data "$PWD/ocr_helper.swift:." \
  --add-data "$PWD/README.md:." \
  --add-data "$PWD/geo:geo" \
  --add-data "$PWD/nebraska_volleyball_galleries.json:." \
  --add-data "$PWD/caitlin_clark_galleries.json:." \
  --add-data "$PWD/nebraska_volleyball_roster.json:." \
  --add-data "$PWD/outfit_refs.npz:." \
  --add-data "$PWD/photo_browser_icon.png:." \
  --workpath build/pyinstaller --distpath dist --specpath build \
  photo_browser.py

APP="dist/Photo Browser for Mac.app"
PLIST="$APP/Contents/Info.plist"
plist_set() {   # key type value — Set, or Add when the key isn't there yet
  /usr/libexec/PlistBuddy -c "Set :$1 $3" "$PLIST" 2>/dev/null || /usr/libexec/PlistBuddy -c "Add :$1 $2 $3" "$PLIST"
}
plist_set CFBundleShortVersionString string "$VERSION"
plist_set CFBundleVersion string "$(date +%Y%m%d%H%M)"
plist_set CFBundleDisplayName string "Photo Browser for Mac"
plist_set LSApplicationCategoryType string public.app-category.photography
plist_set NSHumanReadableCopyright string "Photo Browser"
plist_set NSDesktopFolderUsageDescription string "Photo Browser for Mac shows the files on your Desktop so you can move them to the SSD."
plist_set NSDocumentsFolderUsageDescription string "Photo Browser for Mac shows the files in Documents so you can move them to the SSD."
plist_set NSDownloadsFolderUsageDescription string "Photo Browser for Mac shows the files in Downloads so you can move them to the SSD."
plist_set NSRemovableVolumesUsageDescription string "Photo Browser for Mac copies your photos and videos onto the external SSD."
plist_set NSNetworkVolumesUsageDescription string "Photo Browser for Mac can show files on network drives too."
plist_set NSAppleEventsUsageDescription string "Photo Browser for Mac asks Finder to move originals to the Trash after their copies are verified."

# Editing Info.plist breaks PyInstaller's signature, so sign again (ad hoc — no developer account needed).
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || echo "(couldn't sign the app ad hoc — it still runs)"
echo "Built $APP"

# 4. Install.
if [ "$INSTALL" = 1 ]; then
  if pgrep -f "Photo Browser for Mac.app/Contents/MacOS/Photo Browser for Mac" >/dev/null 2>&1; then
    echo "Photo Browser for Mac is running — quit it, then run this again to install the new build (it's in $PWD/$APP)."
    exit 1
  fi
  if pgrep -f "Safe Finder.app/Contents/MacOS/Safe Finder" >/dev/null 2>&1; then
    echo "Safe Finder (this app's old name) is running — quit it, then run this again (the new build is in $PWD/$APP)."
    exit 1
  fi
  DEST=/Applications
  if [ ! -w "$DEST" ]; then
    DEST="$HOME/Applications"
    mkdir -p "$DEST"
  fi
  rm -rf "$DEST/Photo Browser for Mac.app"
  ditto "$APP" "$DEST/Photo Browser for Mac.app"
  echo "Installed $DEST/Photo Browser for Mac.app — open it from Launchpad or Spotlight."
  for OLD in "/Applications/Safe Finder.app" "$HOME/Applications/Safe Finder.app"; do
    if [ -d "$OLD" ]; then
      rm -rf "$OLD" && echo "Removed $OLD — the app under its old name; this one has taken over its settings and data."
    fi
  done
  echo "The first time, macOS asks whether Photo Browser for Mac may use Desktop, Documents, Downloads and external drives;"
  echo "say yes (System Settings ▸ Privacy & Security ▸ Files and Folders if you change your mind)."
fi