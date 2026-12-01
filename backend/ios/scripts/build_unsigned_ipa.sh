#!/usr/bin/env bash
set -euo pipefail

# Build an unsigned iOS .ipa (Release, generic/platform=iOS) for 7-day free sideloading
# (Sideloadly / AltStore / SideStore) without requiring a paid Apple Developer account.
# Supports --check-only to verify script/project structure when full Xcode.app is absent.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
OUT_DIR=""
CHECK_ONLY=0

for arg in "$@"; do
  case "${arg}" in
    --check-only) CHECK_ONLY=1 ;;
    -h|--help)
      echo "Usage: $0 [--check-only] [OUTPUT_DIR]"
      exit 0
      ;;
    *)
      OUT_DIR="${arg}"
      ;;
  esac
done

OUT_DIR="${OUT_DIR:-${IOS_DIR}/build/unsigned-ipa}"
INFO_PLIST="${IOS_DIR}/Mimi/Info.plist"
VERSION="$(python3 -c 'import plistlib,sys; print(plistlib.load(open(sys.argv[1],"rb")).get("CFBundleShortVersionString","1.8.0"))' "${INFO_PLIST}")"

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  echo "UNSIGNED_IPA_SCRIPT_CHECK=PASS (version=${VERSION}, out_dir=${OUT_DIR})"
  bash "${SCRIPT_DIR}/testflight_local.sh" --preflight-only
  exit 0
fi

if ! xcodebuild -version >/dev/null 2>&1 || ! xcodebuild -showsdks 2>/dev/null | grep -q "iphoneos"; then
  echo "error: Full Xcode.app with iphoneos SDK is required to compile Mimi.app for iPhone." >&2
  echo "Tip: Run via Codemagic (codemagic.yaml, free 500 macOS mins/mo for private repos) or an Xcode-equipped Mac." >&2
  exit 1
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mimi-unsigned-ipa.XXXXXX")"
trap 'rm -rf "${WORK_DIR}"' EXIT
SYMROOT="${WORK_DIR}/symroot"
OBJROOT="${WORK_DIR}/objroot"

xcodebuild build \
  -project "${IOS_DIR}/Mimi.xcodeproj" \
  -scheme Mimi \
  -configuration Release \
  -sdk iphoneos \
  -destination 'generic/platform=iOS' \
  SYMROOT="${SYMROOT}" \
  OBJROOT="${OBJROOT}" \
  CODE_SIGNING_ALLOWED=NO \
  CODE_SIGNING_REQUIRED=NO \
  CODE_SIGN_IDENTITY="" \
  CODE_SIGNING_STYLE=Manual \
  AD_HOC_CODE_SIGNING_ALLOWED=YES

APP_PATH="${SYMROOT}/Release-iphoneos/Mimi.app"
if [[ ! -d "${APP_PATH}" ]]; then
  APP_PATH="$(find "${WORK_DIR}" -type d -name 'Mimi.app' | head -n 1)"
fi
if [[ -z "${APP_PATH}" || ! -d "${APP_PATH}" ]]; then
  echo "error: Built Mimi.app not found under ${WORK_DIR}" >&2
  exit 1
fi
if [[ ! -f "${APP_PATH}/WebAssets/index.html" ]]; then
  echo "error: Staged WebAssets/index.html missing inside ${APP_PATH}" >&2
  exit 1
fi

rm -rf "${APP_PATH}/_CodeSignature"
PAYLOAD_STAGE="${WORK_DIR}/ipa-stage"
mkdir -p "${PAYLOAD_STAGE}/Payload" "${OUT_DIR}"
cp -R "${APP_PATH}" "${PAYLOAD_STAGE}/Payload/Mimi.app"

IPA_NAME="Mimi-${VERSION}-unsigned.ipa"
IPA_PATH="${OUT_DIR}/${IPA_NAME}"
rm -f "${IPA_PATH}"
(cd "${PAYLOAD_STAGE}" && zip -qry "${IPA_PATH}" Payload)

(cd "${OUT_DIR}" && shasum -a 256 "${IPA_NAME}" > SHA256SUMS.txt)
echo "Built unsigned IPA: ${IPA_PATH}"
cat "${OUT_DIR}/SHA256SUMS.txt"
