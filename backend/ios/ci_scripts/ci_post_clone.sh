#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PROJECT="${IOS_DIR}/Mimi.xcodeproj"
PBXPROJ="${PROJECT}/project.pbxproj"
INFO_PLIST="${IOS_DIR}/Mimi/Info.plist"
LOCKFILE="${PROJECT}/project.xcworkspace/xcshareddata/swiftpm/Package.resolved"

fail() {
  echo "error: $*" >&2
  exit 1
}

echo "=== Mimi iOS Xcode Cloud Post-Clone ==="
[[ -f "${PBXPROJ}" && -f "${INFO_PLIST}" ]] || fail "Mimi project or Info.plist missing under ${IOS_DIR}"
BUILD_NUMBER="${CI_BUILD_NUMBER:-}"
if [[ -n "${BUILD_NUMBER}" || "${CI_XCODE_CLOUD:-}" == TRUE ]]; then
  [[ "${BUILD_NUMBER}" =~ ^[0-9]+$ && "${BUILD_NUMBER}" =~ [1-9] ]] || fail "CI_BUILD_NUMBER must be a positive integer"
fi

# The build phase uses this same bundler, which selects ios/ or backend/ios/
# relative to the script and supports the pre-staged WebAssets fallback.
TMP_STAGE="$(mktemp -d "${TMPDIR:-/tmp}/mimi-post-clone.XXXXXX")"
trap 'rm -rf "${TMP_STAGE}"' EXIT
bash "${IOS_DIR}/scripts/bundle_assets.sh" "${TMP_STAGE}/WebAssets"

python3 - "${TMP_STAGE}/WebAssets" <<'PY'
from html.parser import HTMLParser
from pathlib import Path
from sys import argv
from urllib.parse import unquote, urlsplit


class AssetReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = set()
        self.stylesheets = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("src"):
            self.scripts.add(attrs["src"])
        if tag == "link" and "stylesheet" in (attrs.get("rel") or "").lower().split():
            if attrs.get("href"):
                self.stylesheets.add(attrs["href"])


root = Path(argv[1]).resolve()
index = root / "index.html"
if not index.is_file() or not index.stat().st_size or not (root / "web").is_dir():
    raise SystemExit("error: staged WebAssets must contain a nonempty index.html and a web directory")

references = AssetReferences()
references.feed(index.read_text(encoding="utf-8"))
references.close()


def local_assets(urls):
    for url in sorted(urls):
        parts = urlsplit(url)
        if not parts.scheme and not parts.netloc:
            yield unquote(parts.path).lstrip("/")


scripts = set(local_assets(references.scripts))
if not scripts:
    raise SystemExit("error: staged WebAssets index.html has no local script entry point")
for path in sorted(scripts | set(local_assets(references.stylesheets))):
    asset = (root / path).resolve()
    if root not in asset.parents or not asset.is_file() or not asset.stat().st_size:
        raise SystemExit(f"error: missing or invalid staged WebAssets resource {path!r}")
PY

xcodebuild -version
SDKS="$(xcodebuild -showsdks)"
[[ "${SDKS}" == *"-sdk iphoneos"* ]] || fail "Selected Xcode has no iOS device SDK"

# Xcode Cloud resolves remote packages from the project's committed lockfile.
# Verify pins for DeviceKit, SFSafeSymbols, and any other declared remote
# packages before asking Xcode to resolve.
REMOTE_COUNT="$(python3 - "${PBXPROJ}" "${LOCKFILE}" <<'PY'
import json
from pathlib import Path
import plistlib
import subprocess
import sys

project, lockfile = map(Path, sys.argv[1:])
try:
    xml = subprocess.check_output(["plutil", "-convert", "xml1", "-o", "-", str(project)])
    objects = plistlib.loads(xml)["objects"]
    locations = [
        item["repositoryURL"] for item in objects.values()
        if item["isa"] == "XCRemoteSwiftPackageReference"
    ]
    if locations:
        if not lockfile.is_file():
            raise SystemExit("error: remote Swift packages require a committed Package.resolved")
        lock = json.loads(lockfile.read_text(encoding="utf-8"))
        if lock["version"] == 1:
            pins, location_key = lock["object"]["pins"], "repositoryURL"
        else:
            pins, location_key = lock["pins"], "location"

        def location_key_for(url):
            return url.rstrip("/").removesuffix(".git")

        pinned = {
            location_key_for(pin[location_key])
            for pin in pins if pin["state"].get("revision")
        }
        missing = [url for url in locations if location_key_for(url) not in pinned]
        if missing:
            raise SystemExit("error: missing Swift package pins for " + ", ".join(missing))
except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
    raise SystemExit(f"error: could not read Swift package configuration ({type(exc).__name__})")
print(len(locations))
PY
)"

SPM_FLAGS=()
if [[ "${REMOTE_COUNT}" != 0 ]]; then
  SPM_FLAGS+=(-onlyUsePackageVersionsFromResolvedFile)
fi
echo "Resolving Mimi Swift packages (${REMOTE_COUNT} remote references)"
xcodebuild -resolvePackageDependencies -project "${PROJECT}" -scheme Mimi \
  -clonedSourcePackagesDirPath "${TMP_STAGE}/SourcePackages" \
  ${SPM_FLAGS[@]+"${SPM_FLAGS[@]}"} || fail "Mimi Swift package resolution failed"

if [[ -n "${BUILD_NUMBER}" ]]; then
  python3 - "${PBXPROJ}" "${INFO_PLIST}" "${BUILD_NUMBER}" <<'PY'
from pathlib import Path
import plistlib
import re
import sys

project, plist = map(Path, sys.argv[1:3])
number = sys.argv[3]
project_text = project.read_text(encoding="utf-8")
updated, count = re.subn(
    r'(?m)^(\s*CURRENT_PROJECT_VERSION\s*=\s*)[^;\r\n]+;',
    r'\g<1>' + number + ';',
    project_text,
)
if count == 0:
    raise SystemExit("error: no CURRENT_PROJECT_VERSION settings found in Mimi project")
original_plist = plist.read_bytes()
info = plistlib.loads(original_plist)
info["CFBundleVersion"] = number
plist_format = plistlib.FMT_BINARY if original_plist.startswith(b"bplist00") else plistlib.FMT_XML
updated_plist = plistlib.dumps(info, fmt=plist_format, sort_keys=False)

if updated != project_text:
    project.write_text(updated, encoding="utf-8")
if updated_plist != original_plist:
    plist.write_bytes(updated_plist)
print(f"Synced CI_BUILD_NUMBER={number} to {count} Xcode settings and Info.plist")
PY
fi

echo "Xcode Cloud post-clone preparation complete."
