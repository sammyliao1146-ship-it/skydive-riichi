#!/bin/bash
set -eu
cd "$(dirname "$0")"
out="${1:-$(mktemp -d)}"
bash build.sh "$out" --uitest
"$out/雀魂助手.app/Contents/MacOS/TableAssistant" ../示例 "$out"
