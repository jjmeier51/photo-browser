#!/bin/sh
# AI Director's core — the catalog, a request's form, the job store, the prepared words, the long-stretch plan,
# how Astria's answers and refusals are read, and every path of the request that costs money — compiled with a
# plain Swift toolchain (no Xcode, no iOS) and run against made-up answers. Nothing here touches the network:
# Astria's answers are written by the test. The catalog it reads is a copy of the real one (Jan 1, 2027),
# cut down to the families the app features.
#
#   SWIFTC=/path/to/swiftc sh Videoza/tests/ai/run.sh
set -e
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
: "${SWIFTC:=swiftc}"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$root/Videoza/Videoza/AI/VZAICore.swift" "$root/Videoza/Videoza/AI/VZAIClient.swift" "$here/Tests.swift" "$work/"
cp "$here/catalog.json" "$work/"
cd "$work"
"$SWIFTC" -swift-version 5 -default-isolation MainActor \
    -enable-upcoming-feature NonisolatedNonsendingByDefault -enable-upcoming-feature InferIsolatedConformances \
    -enable-upcoming-feature MemberImportVisibility -parse-as-library \
    VZAICore.swift VZAIClient.swift Tests.swift -o aitest
./aitest "$work/catalog.json"
