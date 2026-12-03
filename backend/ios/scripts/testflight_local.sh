#!/usr/bin/env bash
set -euo pipefail

# Local Mimi iOS preflight, Release archive, Export (.ipa), and TestFlight upload script.
# Modes:
#   --preflight-only   Validate repo readiness cleanly + report host Xcode/signing/ASC readiness.
#   --archive-only     Build Release .xcarchive and export .ipa locally without uploading.
#   --upload           Build Release .xcarchive, export .ipa, and upload to App Store Connect / TestFlight.
#   --xcode-cloud      Trigger an existing Xcode Cloud workflow for a published Git ref.
#   --check-xcode      Validate the installed Xcode and iPhoneOS SDK for App Store Connect.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${IOS_DIR}/.." && pwd)"
MODE="preflight"

for arg in "$@"; do
  case "${arg}" in
    --preflight-only) MODE="preflight" ;;
    --archive-only) MODE="archive" ;;
    --upload) MODE="upload" ;;
    --xcode-cloud) MODE="cloud" ;;
    --check-xcode) MODE="check-xcode" ;;
    -h|--help)
      echo "Usage: $0 [--preflight-only | --archive-only | --upload | --xcode-cloud | --check-xcode]"
      echo "Env for --archive-only / --upload:"
      echo "  APPLE_TEAM_ID                      Apple Developer Team ID"
      echo "  IOS_BUNDLE_ID                      Bundle ID (default: com.mimi.ios)"
      echo "  IOS_BUILD_NUMBER                   Optional numeric CFBundleVersion override"
      echo "  MIMI_ASSOCIATED_DOMAIN             Universal Links hostname serving the AASA file"
      echo "Env for --upload and --xcode-cloud:"
      echo "  ASC_APP_ID                         App Store Connect app ID (defaults to the bundle ID)"
      echo "  ASC_KEY_ID, ASC_ISSUER_ID, ASC_PRIVATE_KEY_PATH, or a configured asc keychain profile"
      echo "Env for --xcode-cloud:"
      echo "  XCODE_CLOUD_WORKFLOW                Existing workflow name"
      echo "  XCODE_CLOUD_REF                     Published branch or tag"
      exit 0
      ;;
    *)
      echo "Unknown option: ${arg}" >&2
      exit 2
      ;;
  esac
done

check_xcode() {
  local xcode_version sdk_version
  xcode_version="$(xcodebuild -version | awk 'NR==1 {print $2}')" || return 1
  sdk_version="$(xcrun --sdk iphoneos --show-sdk-version)" || return 1
  if [[ ! "${xcode_version%%.*}" =~ ^[0-9]+$ || ! "${sdk_version%%.*}" =~ ^[0-9]+$ ]] ||
    (( ${xcode_version%%.*} < 26 || ${sdk_version%%.*} < 26 )); then
    echo "Apple upload requires Xcode 26+ and the iOS 26+ SDK (found Xcode ${xcode_version}, iOS SDK ${sdk_version})." >&2
    return 1
  fi
  echo "PASS: Xcode ${xcode_version}, iOS SDK ${sdk_version}"
}

BUNDLE_ID="${IOS_BUILD_BUNDLE_ID:-${IOS_BUNDLE_ID:-com.mimi.ios}}"
export ASC_KEY_ID="${ASC_KEY_ID:-${APP_STORE_CONNECT_API_KEY_ID:-}}"
export ASC_ISSUER_ID="${ASC_ISSUER_ID:-${APP_STORE_CONNECT_ISSUER_ID:-}}"
export ASC_PRIVATE_KEY_PATH="${ASC_PRIVATE_KEY_PATH:-${APP_STORE_CONNECT_PRIVATE_KEY_PATH:-}}"
if [[ -z "${ASC_PRIVATE_KEY_PATH}" && -n "${ASC_KEY_ID}" &&
      -f "${HOME}/.appstoreconnect/private_keys/AuthKey_${ASC_KEY_ID}.p8" ]]; then
  export ASC_PRIVATE_KEY_PATH="${HOME}/.appstoreconnect/private_keys/AuthKey_${ASC_KEY_ID}.p8"
fi

if [[ "${MODE}" == "check-xcode" ]]; then
  check_xcode
  exit
fi
if [[ "${MODE}" == "cloud" ]]; then
  exec asc xcode-cloud run --app "${ASC_APP_ID:-${BUNDLE_ID}}" \
    --workflow "${XCODE_CLOUD_WORKFLOW:?Set XCODE_CLOUD_WORKFLOW}" \
    --branch "${XCODE_CLOUD_REF:?Set XCODE_CLOUD_REF}" --wait
fi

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

if plutil -lint "${IOS_DIR}/Mimi.xcodeproj/project.pbxproj" "${INFO_PLIST}" "${PRIVACY_PLIST}" "${IOS_DIR}/Mimi/Mimi.entitlements"; then
  echo "PASS: Xcode project, Info.plist, privacy manifest and entitlements parse"
else
  echo "FAIL: Invalid Xcode project or plist" >&2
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

if ! check_xcode; then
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

if [[ "${MODE}" == "upload" ]] && ! command -v asc >/dev/null; then
  echo "MISSING: asc CLI"
  HOST_READY=0
fi

if [[ "${MIMI_ASSOCIATED_DOMAIN:-}" =~ ^([A-Za-z0-9-]+\.)+[A-Za-z0-9-]+$ ]]; then
  echo "PASS: MIMI_ASSOCIATED_DOMAIN is set"
else
  echo "MISSING: MIMI_ASSOCIATED_DOMAIN hostname"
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
  "MIMI_BUNDLE_IDENTIFIER=${BUNDLE_ID}"
  "MIMI_ASSOCIATED_DOMAIN=${MIMI_ASSOCIATED_DOMAIN}"
)
SIGN_CERT="${IOS_CODE_SIGN_IDENTITY:-iPhone Distribution}"
PROVISIONING_AUTH=()
if [[ -n "${IOS_PROVISIONING_PROFILE_SPECIFIER:-}" ]]; then
  BUILD_ARGS+=(
    "MIMI_CODE_SIGN_STYLE=Manual"
    "MIMI_CODE_SIGN_IDENTITY=${SIGN_CERT}"
    "MIMI_PROVISIONING_PROFILE_SPECIFIER=${IOS_PROVISIONING_PROFILE_SPECIFIER}"
  )
else
  BUILD_ARGS+=(-allowProvisioningUpdates)
  if [[ -n "${ASC_PRIVATE_KEY_PATH}" ]]; then
    [[ -r "${ASC_PRIVATE_KEY_PATH}" ]] || { echo "Cannot read ASC_PRIVATE_KEY_PATH" >&2; exit 1; }
    PROVISIONING_AUTH=(
      -authenticationKeyPath "${ASC_PRIVATE_KEY_PATH}"
      -authenticationKeyID "${ASC_KEY_ID:?Set ASC_KEY_ID}"
      -authenticationKeyIssuerID "${ASC_ISSUER_ID:?Set ASC_ISSUER_ID}"
    )
  fi
fi
if [[ -n "${IOS_BUILD_NUMBER:-}" ]]; then
  BUILD_ARGS+=("CURRENT_PROJECT_VERSION=${IOS_BUILD_NUMBER}")
fi

echo "Archiving Mimi.xcarchive..."
xcodebuild archive "${BUILD_ARGS[@]}" "${PROVISIONING_AUTH[@]+"${PROVISIONING_AUTH[@]}"}"

if [[ -n "${IOS_PROVISIONING_PROFILE_SPECIFIER:-}" ]]; then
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
  <string>manual</string>
  <key>signingCertificate</key>
  <string>${SIGN_CERT}</string>
  <key>provisioningProfiles</key>
  <dict>
    <key>${BUNDLE_ID}</key>
    <string>${IOS_PROVISIONING_PROFILE_SPECIFIER}</string>
  </dict>
  <key>uploadSymbols</key>
  <true/>
</dict>
</plist>
EOF
  echo "Exporting signed IPA (manual App Store profile)..."
  xcodebuild -exportArchive \
    -archivePath "${ARCHIVE_PATH}" \
    -exportPath "${EXPORT_PATH}" \
    -exportOptionsPlist "${EXPORT_PLIST}"
else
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
    -allowProvisioningUpdates "${PROVISIONING_AUTH[@]+"${PROVISIONING_AUTH[@]}"}"
fi

IPA_PATH="$(find "${EXPORT_PATH}" -maxdepth 2 -name '*.ipa' | head -n 1)"
if [[ -z "${IPA_PATH}" || ! -f "${IPA_PATH}" ]]; then
  echo "error: Export did not produce an .ipa under ${EXPORT_PATH}" >&2
  exit 1
fi
echo "IPA_SHA256: $(shasum -a 256 "${IPA_PATH}" | awk '{print $1}')"

if [[ "${MODE}" == "archive" ]]; then
  OUTPUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mimi-ios-export.XXXXXX")"
  mv "${ARCHIVE_PATH}" "${EXPORT_PATH}" "${OUTPUT_DIR}/"
  echo "Archive & export completed at ${OUTPUT_DIR}."
  exit 0
fi

asc builds upload --app "${ASC_APP_ID:-${BUNDLE_ID}}" --ipa "${IPA_PATH}" --wait
