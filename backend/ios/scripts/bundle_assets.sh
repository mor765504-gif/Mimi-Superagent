#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
FRONTEND_DIR="${REPO_ROOT}/frontend"
DEST_DIR="${1:-${TARGET_BUILD_DIR:+${TARGET_BUILD_DIR}/${UNLOCALIZED_RESOURCES_FOLDER_PATH}/WebAssets}}"

if [[ -z "${DEST_DIR}" ]]; then
  DEST_DIR="${REPO_ROOT}/ios/build/WebAssets"
fi

if [[ ! -f "${FRONTEND_DIR}/index.html" || ! -d "${FRONTEND_DIR}/web" ]]; then
  echo "error: frontend/index.html or frontend/web missing under ${FRONTEND_DIR}" >&2
  exit 1
fi

rm -rf "${DEST_DIR}"
mkdir -p "${DEST_DIR}"
cp "${FRONTEND_DIR}/index.html" "${DEST_DIR}/index.html"
rsync -a --exclude='.DS_Store' --exclude='*.map' "${FRONTEND_DIR}/web" "${DEST_DIR}/"
echo "Staged WebAssets into ${DEST_DIR}"
