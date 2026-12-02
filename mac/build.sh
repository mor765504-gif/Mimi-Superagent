#!/bin/sh
set -eu
DEST=${1:?Usage: mac/build.sh /absolute/output/directory}
case "$DEST" in /*) ;; *) echo 'Destination must be absolute' >&2; exit 2;; esac
SOURCE=${2:-}
TEST_HOME=${3:-}
if [ -n "$TEST_HOME" ]; then case "$TEST_HOME" in /*) ;; *) echo "Test home must be absolute" >&2; exit 2;; esac; fi
APP="$DEST/Mimi.app"
if [ -e "$APP" ]; then echo 'Destination already exists' >&2; exit 1; fi
mkdir -p "$APP/Contents/MacOS"
xcrun swiftc -target arm64-apple-macos12.0 -O -framework Cocoa -framework WebKit -framework Quartz -framework MapKit -framework CoreLocation "$(dirname "$0")/Mimi.swift" -o "$APP/Contents/MacOS/Mimi"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Mimi</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundleIdentifier</key><string>org.mimi.superagent.local</string>
<key>CFBundleName</key><string>Mimi</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>12.0</string>
<key>CFBundleShortVersionString</key><string>0.1</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
<key>NSCameraUsageDescription</key><string>Mimi uses the camera only when requested by a feature and approved by you.</string>
<key>NSMicrophoneUsageDescription</key><string>Mimi uses the microphone only when requested by a feature and approved by you.</string>
</dict></plist>
PLIST
if [ -n "$TEST_HOME" ]; then
  /usr/libexec/PlistBuddy -c "Add :MimiHome string $TEST_HOME" "$APP/Contents/Info.plist"
  /usr/libexec/PlistBuddy -c "Set :CFBundleIdentifier org.mimi.superagent.test.$(uuidgen | tr '[:upper:]' '[:lower:]')" "$APP/Contents/Info.plist"
fi
mkdir -p "$APP/Contents/Resources"
cp "$(dirname "$0")/tools.py" "$APP/Contents/Resources/tools.py"
cp "$(dirname "$0")/tool-help.html" "$APP/Contents/Resources/tool-help.html"
if [ -f "$(dirname "$0")/AppIcon.icns" ]; then cp "$(dirname "$0")/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"; fi
if [ -f "$(dirname "$0")/AppIcon-Dark.icns" ]; then cp "$(dirname "$0")/AppIcon-Dark.icns" "$APP/Contents/Resources/AppIcon-Dark.icns"; fi
if [ -n "$SOURCE" ]; then
  { [ -f "$SOURCE/backend/deploy/mimi_cli/mimi_harness.py" ] || [ -f "$SOURCE/deploy/mimi_cli/mimi_harness.py" ]; } && [ -f "$SOURCE/frontend/server/app.py" ] || { echo 'Missing Mimi harness or frontend' >&2; exit 1; }
  if find "$SOURCE" -name .git -print -quit | grep -q .; then echo 'Refusing source with Git metadata' >&2; exit 1; fi
  mkdir -p "$APP/Contents/Resources"
  "${MIMI_BUILD_PYTHON:-python3}" "$(dirname "$0")/release.py" export-source --source "$SOURCE" --output "$APP/Contents/Resources/source"
  chmod -R a-w "$APP/Contents/Resources/source"
fi
codesign --force --sign - --timestamp=none "$APP"
codesign --verify --deep --strict "$APP"
printf 'Built %s\n' "$APP"
