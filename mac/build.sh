#!/bin/sh
set -eu
DEST=${1:?Usage: mac/build.sh /absolute/output/directory}
case "$DEST" in /*) ;; *) echo 'Destination must be absolute' >&2; exit 2;; esac
SOURCE=${2:-}
APP="$DEST/Mimi.app"
if [ -e "$APP" ]; then echo 'Destination already exists' >&2; exit 1; fi
mkdir -p "$APP/Contents/MacOS"
xcrun swiftc -O -framework Cocoa -framework WebKit "$(dirname "$0")/Mimi.swift" -o "$APP/Contents/MacOS/Mimi"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Mimi</string>
<key>CFBundleIdentifier</key><string>org.mimi.superagent.local</string>
<key>CFBundleName</key><string>Mimi</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>0.1</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
<key>NSCameraUsageDescription</key><string>Mimi uses the camera only when requested by a feature and approved by you.</string>
<key>NSMicrophoneUsageDescription</key><string>Mimi uses the microphone only when requested by a feature and approved by you.</string>
</dict></plist>
PLIST
if [ -n "$SOURCE" ]; then
  [ -f "$SOURCE/backend/deploy/mimi_cli/mimi_harness.py" ] && [ -f "$SOURCE/frontend/server/app.py" ] || { echo 'Missing Mimi harness or frontend' >&2; exit 1; }
  if find "$SOURCE" -name .git -print -quit | grep -q .; then echo 'Refusing source with Git metadata' >&2; exit 1; fi
  mkdir -p "$APP/Contents/Resources"
  ditto "$SOURCE" "$APP/Contents/Resources/source"
fi
printf 'Built %s\n' "$APP"
