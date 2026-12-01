#!/usr/bin/env bash
set -euo pipefail

# Build an unsigned iOS .ipa (Release, generic/platform=iOS) for 7-day free sideloading
# (Sideloadly / AltStore / SideStore) on iPhone (including iPhone 18 Pro) without requiring
# a paid Apple Developer account.
# Supports:
#   --check-only                              Verify project, plists, Swift sources, and WebAssets
#   --stage-source-bundle [<out_dir_or_tar>]  Stage clean source + WebAssets tarball + SHA256SUMS.txt
#                                             (for Xcode-less hosts / Codemagic / remote Xcode Mac)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${IOS_DIR}/.." && pwd)"
OUT_DIR=""
CHECK_ONLY=0
STAGE_SOURCE_BUNDLE=0
STAGE_TARGET=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --check-only)
      CHECK_ONLY=1
      shift
      ;;
    --stage-source-bundle)
      STAGE_SOURCE_BUNDLE=1
      if [[ $# -gt 1 && "$2" != -* ]]; then
        STAGE_TARGET="$2"
        shift 2
      else
        shift
      fi
      ;;
    --stage-source-bundle=*)
      STAGE_SOURCE_BUNDLE=1
      STAGE_TARGET="${1#*=}"
      shift
      ;;
    -h|--help)
      echo "Usage: $0 [--check-only] [--stage-source-bundle [OUT_DIR_OR_TAR]] [OUTPUT_DIR]"
      exit 0
      ;;
    *)
      OUT_DIR="$1"
      shift
      ;;
  esac
done

OUT_DIR="${OUT_DIR:-${IOS_DIR}/build/unsigned-ipa}"
INFO_PLIST="${IOS_DIR}/Mimi/Info.plist"
PBXPROJ="${IOS_DIR}/Mimi.xcodeproj/project.pbxproj"
VERSION="$(python3 -c 'import plistlib,sys; print(plistlib.load(open(sys.argv[1],"rb")).get("CFBundleShortVersionString","1.8.0"))' "${INFO_PLIST}")"

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  plutil -lint "${PBXPROJ}" "${INFO_PLIST}"
  echo "UNSIGNED_IPA_SCRIPT_CHECK=PASS (version=${VERSION}, out_dir=${OUT_DIR})"
  bash "${SCRIPT_DIR}/testflight_local.sh" --preflight-only
  exit 0
fi

if [[ "${STAGE_SOURCE_BUNDLE}" -eq 1 ]]; then
  plutil -lint "${PBXPROJ}" "${INFO_PLIST}"
  bash "${SCRIPT_DIR}/testflight_local.sh" --preflight-only

  TARGET="${STAGE_TARGET:-${OUT_DIR}}"
  if [[ "${TARGET}" == "${IOS_DIR}/build/unsigned-ipa" && -z "${STAGE_TARGET}" ]]; then
    TARGET="${IOS_DIR}/build/source-bundle"
  fi
  if [[ "${TARGET}" == *.tar.gz || "${TARGET}" == *.tgz ]]; then
    TAR_PATH="${TARGET}"
    TAR_DIR="$(dirname "${TAR_PATH}")"
  else
    TAR_DIR="${TARGET}"
    TAR_PATH="${TAR_DIR}/mimi-vnext18-ios-iphone18pro-source.tar.gz"
  fi

  mkdir -p "${TAR_DIR}"
  TAR_DIR="$(cd "${TAR_DIR}" && pwd)"
  TAR_PATH="${TAR_DIR}/$(basename "${TAR_PATH}")"
  TAR_NAME="$(basename "${TAR_PATH}")"

  WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/mimi-ios-source-bundle.XXXXXX")"
  trap 'rm -rf "${WORK_DIR}"' EXIT
  BUNDLE_NAME="mimi-vnext18-ios-iphone18pro-source"
  STAGE_ROOT="${WORK_DIR}/${BUNDLE_NAME}"
  mkdir -p "${STAGE_ROOT}/ios" "${STAGE_ROOT}/frontend"

  rsync -a \
    --exclude='.git' \
    --exclude='.DS_Store' \
    --exclude='build' \
    --exclude='WebAssets' \
    --exclude='xcuserdata' \
    --exclude='*.xcuserstate' \
    "${IOS_DIR}/" "${STAGE_ROOT}/ios/"

  if [[ -f "${REPO_ROOT}/codemagic.yaml" ]]; then
    cp "${REPO_ROOT}/codemagic.yaml" "${STAGE_ROOT}/codemagic.yaml"
  fi

  if [[ ! -f "${REPO_ROOT}/frontend/index.html" || ! -d "${REPO_ROOT}/frontend/web" ]]; then
    echo "error: frontend/index.html or frontend/web missing under ${REPO_ROOT}/frontend" >&2
    exit 1
  fi
  cp "${REPO_ROOT}/frontend/index.html" "${STAGE_ROOT}/frontend/index.html"
  rsync -a --exclude='.DS_Store' --exclude='*.map' "${REPO_ROOT}/frontend/web" "${STAGE_ROOT}/frontend/"

  bash "${STAGE_ROOT}/ios/scripts/bundle_assets.sh" "${STAGE_ROOT}/ios/WebAssets"

  for required_path in \
    "${STAGE_ROOT}/ios/Mimi.xcodeproj/project.pbxproj" \
    "${STAGE_ROOT}/ios/Mimi/Info.plist" \
    "${STAGE_ROOT}/ios/Mimi/MultiAgentActivityModel.swift" \
    "${STAGE_ROOT}/ios/Mimi/MultiAgentActivityView.swift" \
    "${STAGE_ROOT}/ios/WebAssets/index.html" \
    "${STAGE_ROOT}/ios/WebAssets/web"; do
    if [[ ! -e "${required_path}" ]]; then
      echo "error: Staged source bundle missing required path: ${required_path}" >&2
      exit 1
    fi
  done

  WANZI_COUNT="$(find "${STAGE_ROOT}/ios/Mimi/Assets.xcassets" -maxdepth 1 -type d -name 'Mimi-wanzi-*.imageset' | wc -l | tr -d ' ')"
  if [[ "${WANZI_COUNT}" -lt 7 ]]; then
    echo "error: Expected >=7 Mimi-wanzi-*.imageset assets in staged bundle, found ${WANZI_COUNT}" >&2
    exit 1
  fi

  if find "${STAGE_ROOT}" -name '.git' | grep -q .; then
    echo "error: .git metadata must not be present in staged source bundle" >&2
    exit 1
  fi

  rm -f "${TAR_PATH}"
  tar -C "${WORK_DIR}" -czf "${TAR_PATH}" "${BUNDLE_NAME}"
  (cd "${TAR_DIR}" && shasum -a 256 "${TAR_NAME}" > SHA256SUMS.txt)

  echo "Staged iOS iPhone 18 Pro source bundle: ${TAR_PATH}"
  cat "${TAR_DIR}/SHA256SUMS.txt"
  if ! xcodebuild -version >/dev/null 2>&1 || ! xcodebuild -showsdks 2>/dev/null | grep -q "iphoneos"; then
    echo "HOST_XCODE_SDK=WAIT_HOST_XCODE_SDK (source+WebAssets tarball ready for Xcode-equipped Mac or Codemagic .ipa build)"
  fi
  exit 0
fi

if ! xcodebuild -version >/dev/null 2>&1 || ! xcodebuild -showsdks 2>/dev/null | grep -q "iphoneos"; then
  echo "WAIT_HOST_XCODE_SDK: Full Xcode.app with iphoneos SDK is required to compile Mimi.app for iPhone 18 Pro." >&2
  echo "Tip: Run '$0 --stage-source-bundle' to produce mimi-vnext18-ios-iphone18pro-source.tar.gz, or build via Codemagic (codemagic.yaml)." >&2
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
