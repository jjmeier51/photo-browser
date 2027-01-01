#!/bin/sh
# Videoza's document model, its notes (tags, origins) and the hand-off format it shares with Photo Browser,
# compiled with a plain Swift toolchain (no Xcode, no iOS) and run: a project with Videoza's additions must
# survive a save and a load, older and newer documents must open, the tags of a result must be the used
# sources' union, and a hand-off must read back as written.
#
#   SWIFTC=/path/to/swiftc sh Videoza/tests/model/run.sh
#
# The sources are the app's own files; only the two imports Linux lacks are taken out, and Stubs.swift stands
# in for CMTime and the app group's folder.
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
: "${SWIFTC:=swiftc}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
sed -e 's/^import CoreMedia$//' -e 's/^import CoreGraphics$//' "$root/Videoza/Videoza/Engine/VEModel.swift" > "$work/VEModel.swift"
sed -e 's/^import CoreGraphics$//' "$root/Videoza/Videoza/VZModel.swift" > "$work/VZModel.swift"
cp "$root/Videoza/Videoza/VZNotes.swift" "$root/PhotoBrowser/VideozaLink.swift" "$here/Stubs.swift" "$here/Tests.swift" "$work/"
# AI Director's marks on a clip and its timeline arithmetic (they need the model, so they are checked with it).
cp "$root/Videoza/Videoza/AI/VZAICore.swift" "$root/Videoza/Videoza/AI/VZAITimeline.swift" "$work/"
cd "$work"
"$SWIFTC" -swift-version 5 -default-isolation MainActor \
    -enable-upcoming-feature NonisolatedNonsendingByDefault -enable-upcoming-feature InferIsolatedConformances \
    -enable-upcoming-feature MemberImportVisibility -parse-as-library \
    Stubs.swift VEModel.swift VZModel.swift VZNotes.swift VideozaLink.swift VZAICore.swift VZAITimeline.swift Tests.swift -o modeltest
./modeltest
