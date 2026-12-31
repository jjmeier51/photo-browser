#!/bin/sh
# The SimpCity checks that need no Mac, no iPhone and no website.
#
#   sh mac/tests/simpcity/run.sh                      the Mac's shared thread list (store + window, headless)
#   SWIFTC=/path/to/swiftc sh mac/tests/simpcity/run.sh    …and the iPhone's side of it, compiled and run
#
# With SWIFTC set (Swift 6.2; Linux or macOS), PhotoBrowser/SimpCityThreads.swift and SimpCityExtras.swift are
# built with stand-ins for the app's own types (Stubs.swift) and run against cases the Mac's Python makes
# (make_cases.py): the words beside a link, the tags they give, the sizes and the "busy" answers must come out
# the same on both, and each app must read the thread list the other wrote. See docs/feature-notes.md §7.4d-4.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
MAC=$(cd "$HERE/../.." && pwd)
OUT=${OUT:-${TMPDIR:-/tmp}/simpcity-tests}
mkdir -p "$OUT"
python3 "$HERE/test_threads.py"
QT_QPA_PLATFORM=offscreen python3 "$HERE/test_threads_window.py"
QT_QPA_PLATFORM=offscreen python3 "$HERE/test_downloader_window.py"      # (page loads held back: no website is asked)
if [ -n "$SWIFTC" ]; then
    python3 "$HERE/make_cases.py" "$OUT/cases.json"
    "$SWIFTC" -swift-version 5 -default-isolation MainActor -enable-upcoming-feature NonisolatedNonsendingByDefault \
        -Onone -parse-as-library "$HERE/Stubs.swift" "$MAC/../PhotoBrowser/SimpCityThreads.swift" \
        "$MAC/../PhotoBrowser/SimpCityExtras.swift" "$HERE/Tests.swift" -o "$OUT/sctests"
    "$OUT/sctests" "$OUT/cases.json" "$MAC"
fi
