#!/bin/bash
# Both ordinary builds and the offline test driver load the same signed resources.
set -eu
cd "$(dirname "$0")"
out="${1:-..}"
app="$out/雀魂助手.app"
test -d "$out" || mkdir -p "$out"
if test -e "$app"; then echo "目标已有雀魂助手.app，请另选输出目录。" >&2; exit 1; fi
resources="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$resources"
cp Info.plist "$app/Contents/"
cp glyphs.json "$resources/"
cp ../示例/{left,across,right,meld_left,meld_across,meld_right}.png "$resources/"
cp ../skydive-three-rivers/SKILL.md "$resources/SKILL.md"
cp ../skydive-play-riichi/SKILL.md "$resources/Play.md"
cp ../skydive-play-riichi/references/{direct,rounds}.md "$resources/"
cp ../skydive-play-riichi/scripts/{local_human,river_delta}.py "$resources/"
flags=(-O)
if test "${2:-}" = "--uitest"; then flags=(-O -g -D UITEST UITest.swift); fi
swiftc -swift-version 5 "${flags[@]}" -target arm64-apple-macosx14.0 -module-cache-path "${TMPDIR:-/tmp}/river-swift-modules" \
  Rivers.swift Clarity.swift Selector.swift Receiver.swift Session.swift Notes.swift \
  FaceReader.swift BoardVision.swift DirectRiichi.swift Table.swift DecisionPanel.swift CurrentBoard.swift Main.swift -o "$app/Contents/MacOS/TableAssistant"
codesign --sign - --identifier local.riichi.TableAssistant "$app"
codesign --verify --deep --strict "$app"
echo "$app"
