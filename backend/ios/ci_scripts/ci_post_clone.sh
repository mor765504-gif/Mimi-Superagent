#!/usr/bin/env bash
set -euo pipefail

# Xcode Cloud post-clone hook: validates frontend assets, Xcode toolchain, and syncs CI build numbers.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${IOS_DIR}/.." && pwd)"
if [[ ! -f "${REPO_ROOT}/frontend/index.html" && "$(basename "${REPO_ROOT}")" == "backend" ]]; then
  REPO_ROOT="$(cd "${REPO_ROOT}/.." && pwd)"
fi

echo "=== Mimi iOS Xcode Cloud Post-Clone ==="
echo "Xcode / SDK Check:"
xcodebuild -version || true
xcodebuild -showsdks | grep -E "iphoneos|iphonesimulator" || true

if [[ ! -f "${REPO_ROOT}/frontend/index.html" || ! -d "${REPO_ROOT}/frontend/web" ]]; then
  echo "error: frontend/index.html or frontend/web missing under ${REPO_ROOT}/frontend" >&2
  exit 1
fi

TMP_STAGE="$(mktemp -d "${TMPDIR:-/tmp}/mimi-webassets-preflight.XXXXXX")"
trap 'rm -rf "${TMP_STAGE}"' EXIT
bash "${IOS_DIR}/scripts/bundle_assets.sh" "${TMP_STAGE}"

if [[ -n "${CI_BUILD_NUMBER:-}" && "${CI_BUILD_NUMBER}" =~ ^[0-9]+$ ]]; then
  echo "Applying CI_BUILD_NUMBER=${CI_BUILD_NUMBER} to project and Info.plist"
  PBXPROJ="${IOS_DIR}/Mimi.xcodeproj/project.pbxproj"
  INFO_PLIST="${IOS_DIR}/Mimi/Info.plist"
  python3 - "${PBXPROJ}" "${INFO_PLIST}" "${CI_BUILD_NUMBER}" <<'PY'
import pathlib
import plistlib
import re
import sys

pbx_path = pathlib.Path(sys.argv[1])
plist_path = pathlib.Path(sys.argv[2])
build_num = sys.argv[3]

pbx_text = pbx_path.read_text(encoding="utf-8")
pbx_text = re.sub(
    r"CURRENT_PROJECT_VERSION = [0-9]+;",
    f"CURRENT_PROJECT_VERSION = {build_num};",
    pbx_text,
)
pbx_path.write_text(pbx_text, encoding="utf-8")

with plist_path.open("rb") as fh:
    info = plistlib.load(fh)
info["CFBundleVersion"] = build_num
with plist_path.open("wb") as fh:
    plistlib.dump(info, fh, sort_keys=False)
PY
fi

echo "Xcode Cloud post-clone preparation complete."
