#!/bin/bash
# Compile and run the holdout scene self-check without showing a window.
set -eu
cd "$(dirname "$0")/../../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
swiftc -swift-version 5 -target arm64-apple-macosx12.0 \
  tools/realtime/holdout/green/Scenes.swift -o "$tmp/Scenes"
"$tmp/Scenes" --self-check
