#!/bin/bash
set -eu
cd "$(dirname "$0")"
temp=$(mktemp -d)
dest=${2:-"$temp/示例"}
mkdir -p "$dest"
swiftc -swift-version 5 -module-cache-path "${TMPDIR:-/tmp}/river-swift-modules" Rivers.swift Clarity.swift Receiver.swift Check.swift -o "$temp/check"
"$temp/check" "$1" "$dest"
