#!/bin/sh
# The Local Folders sync engine, run against real folders — away from the iPhone.
#
# Builds the `LocalSync` enum of PhotoBrowser/LocalSync.swift (everything above "// MARK: - The library's side":
# the scan, the plan and `execute`, which have no app in them) with stand-ins for the app's own types (Stubs.swift),
# and runs Tests.swift: scripted cases plus rounds of random changes to both sides that must end with the two the
# same and nothing new or edited lost. See docs/feature-notes.md §13.2f.
#
#   SWIFTC=/path/to/swiftc sh docs/local-sync-tests/run.sh        (Swift 6.2; Linux or macOS)
#
# Change a rule in `plan` / `execute` only against this. It says nothing about the app's side or the screens.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
SRC="$HERE/../../PhotoBrowser/LocalSync.swift"
OUT=${OUT:-${TMPDIR:-/tmp}/local-sync-tests}
mkdir -p "$OUT"
# The engine alone; UIKit dropped, and three things Linux's Foundation lacks swapped for what it has.
awk '/^\/\/ MARK: - The library.s side/{exit} {print}' "$SRC" \
  | sed -e 's/^import UIKit$//' \
        -e 's/values.isExcludedFromBackup = true/_ = values/' \
        -e 's/\.resourceValues(forKeys: \[\.volumeAvailableCapacityForImportantUsageKey\])/.resourceValues(forKeys: [.volumeAvailableCapacityKey])/' \
        -e 's/values?\.volumeAvailableCapacityForImportantUsage ?? 0/Int64(values?.volumeAvailableCapacity ?? 0)/' \
        -e 's/))?\.volumeAvailableCapacityForImportantUsage$/))?.volumeAvailableCapacity.map(Int64.init)/' \
  > "$OUT/Engine.swift"
"${SWIFTC:-swiftc}" -swift-version 5 -default-isolation MainActor -enable-upcoming-feature NonisolatedNonsendingByDefault \
    -Onone "$HERE/Stubs.swift" "$OUT/Engine.swift" "$HERE/Tests.swift" -o "$OUT/synctests"
"$OUT/synctests"
