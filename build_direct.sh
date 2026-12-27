#!/bin/bash
set -eu
base="$(cd "$(dirname "$0")" && pwd)"
out="${1:?specify a new output directory}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
cd "$base"
cmp DirectRiichi.swift ThreeRivers/Source/DirectRiichi.swift
cmp local_human.py ThreeRivers/skydive-play-riichi/scripts/local_human.py
exec bash ThreeRivers/Source/build.sh "$out"
