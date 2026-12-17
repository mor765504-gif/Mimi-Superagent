#!/bin/bash
set -eu
cd "$(dirname "$0")/../../.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
swiftc -O -swift-version 5 -D MIMI_REALTIME -D MIMI_FRAME_TESTS mac/Realtime/{Intent,ToolCalls,Surface,Ingress,Model,Runtime,HighLoop,TaskContext,VisualBinding,RegionBinding,SpatialSolver,SessionAudit}.swift tools/realtime/holdout/Regions.swift -o "$tmp/regions"
"$tmp/regions"
