#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IOS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${IOS_DIR}/.." && pwd)"
# The private paired release stores iOS under backend/, beside the shared frontend.
if [[ ! -f "${REPO_ROOT}/frontend/index.html" && "$(basename "${REPO_ROOT}")" == "backend" ]]; then
  REPO_ROOT="$(cd "${REPO_ROOT}/.." && pwd)"
fi
FRONTEND_DIR="${REPO_ROOT}/frontend"
PRE_STAGED_DIR="${IOS_DIR}/WebAssets"
DEST_DIR="${1:-${TARGET_BUILD_DIR:+${TARGET_BUILD_DIR}/${UNLOCALIZED_RESOURCES_FOLDER_PATH}/WebAssets}}"

if [[ -z "${DEST_DIR}" ]]; then
  DEST_DIR="${IOS_DIR}/build/WebAssets"
fi

if [[ -f "${FRONTEND_DIR}/index.html" && -d "${FRONTEND_DIR}/web" ]]; then
  SRC_DIR="${FRONTEND_DIR}"
elif [[ -f "${PRE_STAGED_DIR}/index.html" && -d "${PRE_STAGED_DIR}/web" ]]; then
  SRC_DIR="${PRE_STAGED_DIR}"
else
  echo "error: frontend/index.html and frontend/web (or pre-staged ios/WebAssets) missing" >&2
  exit 1
fi

mkdir -p "$(dirname "${DEST_DIR}")"
SRC_CANON="$(cd "${SRC_DIR}" && pwd)"
DEST_CANON=""
if [[ -d "${DEST_DIR}" ]]; then
  DEST_CANON="$(cd "${DEST_DIR}" && pwd)"
fi

if [[ "${SRC_CANON}" == "${DEST_CANON}" ]]; then
  echo "WebAssets already staged at ${DEST_DIR}"
  exit 0
fi

rm -rf "${DEST_DIR}"
mkdir -p "${DEST_DIR}"
cp "${SRC_DIR}/index.html" "${DEST_DIR}/index.html"
rsync -a --exclude='.DS_Store' --exclude='*.map' "${SRC_DIR}/web" "${DEST_DIR}/"
echo "Staged WebAssets into ${DEST_DIR}"
