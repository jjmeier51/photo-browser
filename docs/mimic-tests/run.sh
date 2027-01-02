#!/bin/sh
# The arithmetic of Mimic All Metadata / Make HDR (PhotoBrowser/MimicMath.swift), compiled and run on Linux.
#   SWIFTC=/path/to/swiftc sh docs/mimic-tests/run.sh
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
: "${SWIFTC:=swiftc}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$root/PhotoBrowser/MimicMath.swift" "$here/Tests.swift" "$work/"
cd "$work"
"$SWIFTC" -swift-version 5 -default-isolation MainActor \
    -enable-upcoming-feature NonisolatedNonsendingByDefault -enable-upcoming-feature InferIsolatedConformances \
    -enable-upcoming-feature MemberImportVisibility -parse-as-library \
    MimicMath.swift Tests.swift -o mimictest
./mimictest
