#!/usr/bin/env bash
# C0 runs this ON the selected VPS. This script has no SSH/deployment behavior.
set -euo pipefail
if [[ $# -ne 6 ]]; then
  echo 'usage: stage-candidate.sh LAB_SOURCE LAB_SHA BACKEND_SOURCE BACKEND_SHA NEW_STAGE PYTHON_3_11' >&2
  exit 64
fi
lab_source=$1
lab_sha=$2
backend_source=$3
backend_sha=$4
stage=$5
runtime=$6
[[ $lab_sha =~ ^[0-9a-f]{40}$ && $backend_sha =~ ^[0-9a-f]{40}$ ]] || exit 64
[[ $stage = /* && ! -e $stage ]] || { echo 'NEW_STAGE must be an unused absolute directory' >&2; exit 64; }
[[ $(git -C "$lab_source" rev-parse "$lab_sha^{commit}") = "$lab_sha" ]]
[[ $(git -C "$backend_source" rev-parse "$backend_sha^{commit}") = "$backend_sha" ]]
"$runtime" -c 'import sys,httpx,yaml; assert sys.version_info >= (3,11)'
mkdir -m 700 "$stage"
mkdir -m 700 "$stage/lab" "$stage/backend" "$stage/logs" "$stage/home" "$stage/hermes"
git -C "$lab_source" archive "$lab_sha" | tar -x -C "$stage/lab"
git -C "$backend_source" archive "$backend_sha" | tar -x -C "$stage/backend"
mkdir -p "$stage/lab/.local"
ln -s ../../backend "$stage/lab/.local/backend"
# Metadata identifies only these two archived commits. No env/profile copying.
printf '{"lab":"%s","backend":"%s","boundary":"ISOLATED_EXTERNAL_PROTOCOL_FIXTURES"}\n' "$lab_sha" "$backend_sha" > "$stage/candidate.json"
cd "$stage/lab"
status=0
env -i PATH="$PATH" LANG=C.UTF-8 HOME="$stage/home" HERMES_HOME="$stage/hermes" \
  PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
  "$runtime" -s -m unittest discover -s tests/integration/ui26 -p 'test_*.py' -v \
  > "$stage/logs/integration.log" 2>&1 || status=$?
printf '%s\n' "$status" > "$stage/logs/integration.exit"
printf 'stage=%s\nintegration_exit=%s\n' "$stage" "$status"
# Preserve every failure and synthetic DB/artifact. Never touch systemd, shared
# proxies, production Core/Hermes databases or native consumers.
exit "$status"
