#!/usr/bin/env bash
set -euo pipefail

# Local Mimi iOS preflight, Release archive, Export (.ipa), and TestFlight upload script.
# Modes:
#   --preflight-only   Validate repo readiness cleanly + report host Xcode/signing/ASC readiness.
#   --archive-only     Build Release .xcarchive and export .ipa locally without uploading.
#   --upload           Build Release .xcarchive, export .ipa, and upload to App Store Connect / TestFlight.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${IOS_DIR}/.." && pwd)"
MODE="preflight"

for arg in "$@"; do
  case "${arg}" in
    --preflight-only) MODE="preflight" ;;
    --archive-only) MODE="archive" ;;
    --upload) MODE="upload" ;;
    -h|--help)
      echo "Usage: $0 [--preflight-only | --archive-only | --upload]"
      echo "Env for --archive-only / --upload:"
      echo "  APPLE_TEAM_ID                      Apple Developer Team ID"
      echo "  IOS_BUNDLE_ID                      Bundle ID (default: com.mimi.ios)"
      echo "  IOS_BUILD_NUMBER                   Optional numeric CFBundleVersion override"
      echo "Env additionally required for --upload:"
      echo "  APP_STORE_CONNECT_API_KEY_ID       App Store Connect API Key ID"
      echo "  APP_STORE_CONNECT_ISSUER_ID        App Store Connect Issuer UUID"
      echo "  APP_STORE_CONNECT_PRIVATE_KEY_PATH Optional path (default: ~/.appstoreconnect/private_keys/AuthKey_<KEY_ID>.p8)"
      exit 0
      ;;
    *)
      echo "Unknown option: ${arg}" >&2
      exit 2
      ;;
  esac
done

echo "=== [1/2] Repository Readiness Check ==="
REPO_OK=1

SCHEME_PATH="${IOS_DIR}/Mimi.xcodeproj/xcshareddata/xcschemes/Mimi.xcscheme"
ICON_PATH="${IOS_DIR}/Mimi/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png"
INFO_PLIST="${IOS_DIR}/Mimi/Info.plist"
PRIVACY_PLIST="${IOS_DIR}/Mimi/PrivacyInfo.xcprivacy"

if [[ -f "${SCHEME_PATH}" ]] && xmllint --noout "${SCHEME_PATH}" 2>/dev/null; then
  echo "PASS: Shared scheme valid (${SCHEME_PATH#"${REPO_ROOT}/"})"
else
  echo "FAIL: Shared scheme missing or invalid XML: ${SCHEME_PATH}" >&2
  REPO_OK=0
fi

if xmllint --noout "${INFO_PLIST}" "${PRIVACY_PLIST}" 2>/dev/null; then
  echo "PASS: Info.plist and PrivacyInfo.xcprivacy valid XML"
else
  echo "FAIL: Info.plist or PrivacyInfo.xcprivacy invalid XML" >&2
  REPO_OK=0
fi

if [[ -f "${ICON_PATH}" ]]; then
  ICON_W="$(sips -g pixelWidth "${ICON_PATH}" 2>/dev/null | awk '/pixelWidth/{print $2}')"
  ICON_H="$(sips -g pixelHeight "${ICON_PATH}" 2>/dev/null | awk '/pixelHeight/{print $2}')"
  ICON_ALPHA="$(sips -g hasAlpha "${ICON_PATH}" 2>/dev/null | awk '/hasAlpha/{print $2}')"
  if [[ "${ICON_W}" == "1024" && "${ICON_H}" == "1024" && "${ICON_ALPHA}" == "no" ]]; then
    echo "PASS: AppIcon-1024.png is 1024x1024 RGB with hasAlpha=no"
  else
    echo "FAIL: AppIcon-1024.png must be 1024x1024 with hasAlpha=no (got ${ICON_W}x${ICON_H}, hasAlpha=${ICON_ALPHA})" >&2
    REPO_OK=0
  fi
else
  echo "FAIL: AppIcon-1024.png missing" >&2
  REPO_OK=0
fi

if swiftc -parse "${IOS_DIR}/Mimi/"*.swift "${IOS_DIR}/MimiTests/"*.swift >/dev/null; then
  echo "PASS: swiftc -parse passed for Mimi and MimiTests"
else
  echo "FAIL: swiftc -parse failed" >&2
  REPO_OK=0
fi

TMP_ASSETS="$(mktemp -d "${TMPDIR:-/tmp}/mimi-ios-preflight.XXXXXX")"
trap 'rm -rf "${TMP_ASSETS}"' EXIT
if bash "${IOS_DIR}/scripts/bundle_assets.sh" "${TMP_ASSETS}/WebAssets" >/dev/null && \
   [[ -f "${TMP_ASSETS}/WebAssets/index.html" && -d "${TMP_ASSETS}/WebAssets/web" ]]; then
  echo "PASS: bundle_assets.sh stages WebAssets cleanly"
else
  echo "FAIL: bundle_assets.sh failed to stage WebAssets" >&2
  REPO_OK=0
fi

if [[ "${REPO_OK}" -ne 1 ]]; then
  echo "REPO_READY=FAIL" >&2
  exit 1
fi
echo "REPO_READY=PASS"

echo ""
echo "=== [2/2] Host & Apple Prerequisites Check ==="
HOST_READY=1

XCODE_DEV_DIR="$(xcode-select -p 2>/dev/null || echo "")"
echo "xcode-select: ${XCODE_DEV_DIR:-MISSING}"
if xcodebuild -version >/dev/null 2>&1; then
  XCODE_VER="$(xcodebuild -version | tr '\n' ' ')"
  echo "PASS: ${XCODE_VER}"
else
  echo "MISSING: Full Xcode.app (Xcode 26+ & iOS 26 SDK required for App Store Connect)"
  HOST_READY=0
fi

if xcodebuild -showsdks 2>/dev/null | grep -q "iphoneos"; then
  IOS_SDK="$(xcodebuild -showsdks 2>/dev/null | grep "iphoneos" | head -n 1)"
  echo "PASS: ${IOS_SDK}"
else
  echo "MISSING: iphoneos SDK"
  HOST_READY=0
fi

FREE_GB="$(df -Pg / | awk 'NR==2{print $4}')"
echo "Disk free on /: ${FREE_GB} GiB"

IDENTITY_COUNT="$(security find-identity -v -p codesigning 2>/dev/null | awk '/valid identities found/{print $1}' | tail -n 1)"
IDENTITY_COUNT="${IDENTITY_COUNT:-0}"
if [[ "${IDENTITY_COUNT}" -gt 0 ]]; then
  echo "PASS: ${IDENTITY_COUNT} valid codesigning identity(ies) in Keychain"
else
  echo "MISSING: Valid Apple codesigning certificates (0 identities in Keychain)"
  HOST_READY=0
fi

ASC_KEY_COUNT=0
if [[ -d "${HOME}/.appstoreconnect/private_keys" ]]; then
  ASC_KEY_COUNT="$(find "${HOME}/.appstoreconnect/private_keys" -maxdepth 1 -name 'AuthKey_*.p8' | wc -l | tr -d ' ')"
fi
if [[ "${ASC_KEY_COUNT}" -gt 0 || -n "${APP_STORE_CONNECT_PRIVATE_KEY_PATH:-}" ]]; then
  echo "PASS: App Store Connect API .p8 key file detected"
else
  echo "MISSING: App Store Connect API AuthKey_*.p8 under ~/.appstoreconnect/private_keys"
  HOST_READY=0
fi

if [[ -n "${APPLE_TEAM_ID:-}" ]]; then
  echo "PASS: APPLE_TEAM_ID is set"
else
  echo "MISSING: APPLE_TEAM_ID environment variable"
  HOST_READY=0
fi

if [[ "${HOST_READY}" -eq 1 ]]; then
  echo "HOST_READY=PASS"
else
  echo "HOST_READY=MISSING_PREREQUISITES"
fi

if [[ "${MODE}" == "preflight" ]]; then
  exit 0
fi

if [[ "${HOST_READY}" -ne 1 ]]; then
  echo "error: Cannot run --${MODE} because host Xcode/Apple prerequisites are incomplete." >&2
  exit 1
fi

TEAM_ID="${APPLE_TEAM_ID}"
BUNDLE_ID="${IOS_BUILD_BUNDLE_ID:-${IOS_BUNDLE_ID:-com.mimi.ios}}"
BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mimi-ios-release.XXXXXX")"
trap 'rm -rf "${TMP_ASSETS}" "${BUILD_DIR}"' EXIT
ARCHIVE_PATH="${BUILD_DIR}/Mimi.xcarchive"
EXPORT_PATH="${BUILD_DIR}/export"
EXPORT_PLIST="${BUILD_DIR}/ExportOptions.plist"

BUILD_ARGS=(
  -project "${IOS_DIR}/Mimi.xcodeproj"
  -scheme Mimi
  -configuration Release
  -sdk iphoneos
  -destination 'generic/platform=iOS'
  -archivePath "${ARCHIVE_PATH}"
  "DEVELOPMENT_TEAM=${TEAM_ID}"
  "PRODUCT_BUNDLE_IDENTIFIER=${BUNDLE_ID}"
  -allowProvisioningUpdates
)
if [[ -n "${IOS_BUILD_NUMBER:-}" ]]; then
  BUILD_ARGS+=("CURRENT_PROJECT_VERSION=${IOS_BUILD_NUMBER}")
fi

echo "Archiving Mimi.xcarchive..."
xcodebuild archive "${BUILD_ARGS[@]}"

cat > "${EXPORT_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>method</key>
  <string>app-store-connect</string>
  <key>teamID</key>
  <string>${TEAM_ID}</string>
  <key>signingStyle</key>
  <string>automatic</string>
  <key>uploadSymbols</key>
  <true/>
</dict>
</plist>
EOF

echo "Exporting signed IPA..."
xcodebuild -exportArchive \
  -archivePath "${ARCHIVE_PATH}" \
  -exportPath "${EXPORT_PATH}" \
  -exportOptionsPlist "${EXPORT_PLIST}" \
  -allowProvisioningUpdates

IPA_PATH="$(find "${EXPORT_PATH}" -maxdepth 2 -name '*.ipa' | head -n 1)"
if [[ -z "${IPA_PATH}" || ! -f "${IPA_PATH}" ]]; then
  echo "error: Export did not produce an .ipa under ${EXPORT_PATH}" >&2
  exit 1
fi
echo "IPA_SHA256: $(shasum -a 256 "${IPA_PATH}" | awk '{print $1}')"

if [[ "${MODE}" == "archive" ]]; then
  echo "Archive & export completed at ${EXPORT_PATH}."
  exit 0
fi

KEY_ID="${APP_STORE_CONNECT_API_KEY_ID:?APP_STORE_CONNECT_API_KEY_ID is required for --upload}"
ISSUER_ID="${APP_STORE_CONNECT_ISSUER_ID:?APP_STORE_CONNECT_ISSUER_ID is required for --upload}"
KEY_PATH="${APP_STORE_CONNECT_PRIVATE_KEY_PATH:-${HOME}/.appstoreconnect/private_keys/AuthKey_${KEY_ID}.p8}"
if [[ ! -f "${KEY_PATH}" ]]; then
  echo "error: ASC private key file not found at ${KEY_PATH}" >&2
  exit 1
fi

echo "Uploading IPA to App Store Connect / TestFlight..."
API_PRIVATE_KEYS_DIR="$(dirname "${KEY_PATH}")" xcrun altool --upload-app \
  -f "${IPA_PATH}" \
  -t ios \
  --apiKey "${KEY_ID}" \
  --apiIssuer "${ISSUER_ID}"
echo "Upload command finished cleanly."
