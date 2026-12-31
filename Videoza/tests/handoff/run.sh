#!/bin/sh
# Photo Browser's side of the hand-over with Videoza, run against real folders: what a send comes to (named or
# copied), the copies, and filing a finished video (moved or copied in, dated, never over what is there) —
# with the sources checked untouched throughout.
#
#   SWIFTC=/path/to/swiftc sh Videoza/tests/handoff/run.sh
#
# The code is the app's own: the parts of PhotoBrowser/VideozaBridge.swift that do the file work (everything
# between its "nonisolated" declarations and the screens) and PhotoBrowser/VideozaLink.swift. Stubs.swift
# stands in for DriveWriter, FileActions and the app group's folder.
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
: "${SWIFTC:=swiftc}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
python3 - "$root/PhotoBrowser/VideozaBridge.swift" "$work/Bridge.swift" <<'PY'
import re, sys
s = open(sys.argv[1]).read()
out = ["import Foundation\n"]
# Every top-level nonisolated struct / enum (the file work); the Library extension and the screens stay out.
for m in re.finditer(r'^(?:///[^\n]*\n)*nonisolated (?:struct|enum) \w+[^\n]*\{\n.*?^\}\n', s, re.M | re.S):
    out.append(m.group(0))
text = "\n".join(out)
# (Linux's Foundation has no "for important usage" figure; the plain one stands in. The figure is only shown.)
text = text.replace(".volumeAvailableCapacityForImportantUsageKey", ".volumeAvailableCapacityKey")
text = text.replace("free = v.volumeAvailableCapacityForImportantUsage", "free = v.volumeAvailableCapacity.map(Int64.init)")
out = [text]
open(sys.argv[2], "w").write("\n".join(out))
PY
cp "$root/PhotoBrowser/VideozaLink.swift" "$here/Stubs.swift" "$here/Tests.swift" "$work/"
cd "$work"
"$SWIFTC" -swift-version 5 -default-isolation MainActor \
    -enable-upcoming-feature NonisolatedNonsendingByDefault -enable-upcoming-feature InferIsolatedConformances \
    -enable-upcoming-feature MemberImportVisibility -parse-as-library \
    Stubs.swift VideozaLink.swift Bridge.swift Tests.swift -o handofftest
./handofftest
