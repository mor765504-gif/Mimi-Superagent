#!/usr/bin/env bash
# C0-only local staging on the selected Linux host; no SSH or production action.
set -euo pipefail
[[ $# = 8 ]] || { echo 'usage: stage-native.sh LAB_SOURCE LAB_SHA BACKEND_SOURCE BACKEND_SHA NATIVE_SOURCE NATIVE_SHA NEW_STAGE PYTHON' >&2; exit 64; }
lab_source=$1
lab_sha=$2
backend_source=$3
backend_sha=$4
native_source=$5
native_sha=$6
stage=$7
runtime=$8
[[ $lab_sha =~ ^[0-9a-f]{40}$ && $backend_sha =~ ^[0-9a-f]{40}$ ]]
[[ $native_sha = c07501ec411b5364e5b12b7258c25a6a4c758545 ]]
[[ $stage = /* && ! -e $stage ]] || exit 64
[[ $(git -C "$lab_source" rev-parse "$lab_sha^{commit}") = "$lab_sha" ]]
[[ $(git -C "$backend_source" rev-parse "$backend_sha^{commit}") = "$backend_sha" ]]
[[ $(git -C "$native_source" rev-parse "$native_sha^{commit}") = "$native_sha" ]]
"$runtime" -c 'import sys,httpx,yaml,aiohttp,dotenv,tenacity,rich,pydantic,filelock; assert sys.version_info >= (3,11)'
mkdir -m 700 "$stage"
mkdir -m 700 "$stage/lab" "$stage/backend" "$stage/native-original" "$stage/logs" "$stage/home" "$stage/hermes"
git -C "$lab_source" archive "$lab_sha" | tar -x -C "$stage/lab"
git -C "$backend_source" archive "$backend_sha" | tar -x -C "$stage/backend"
git -C "$native_source" archive "$native_sha" | tar -x -C "$stage/native-original"
cp -R "$stage/native-original" "$stage/native-patched"
printf '%s\n' "$native_sha" > "$stage/native-patched/.ui26-isolated-native"
mkdir -p "$stage/lab/.local"
ln -s ../../backend "$stage/lab/.local/backend"
printf '{"lab":"%s","backend":"%s","native":"%s","boundary":"ISOLATED_NATIVE_SOURCE_EXECUTION_NO_MODEL"}\n' "$lab_sha" "$backend_sha" "$native_sha" > "$stage/candidate.json"
cd "$stage/lab"
run() {
  local name=$1
  shift
  local status=0
  env -i PATH="$PATH" LANG=C.UTF-8 HOME="$stage/home" HERMES_HOME="$stage/hermes" \
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$stage/backend:$stage/backend/core:$stage/lab" \
    UI26_NATIVE_ROOT="$stage/native-patched" UI26_EVIDENCE_DIR=.local/native-evidence \
    "$runtime" -s "$@" > "$stage/logs/$name.log" 2>&1 || status=$?
  printf '%s\n' "$status" > "$stage/logs/$name.exit"
  printf '%s=%s\n' "$name" "$status"
  [[ $status = 0 ]] || final_status=1
}
final_status=0
run patch -c 'from pathlib import Path; import os; from deploy.mimi_cli.ui26_host import prepare_native_sources; print(prepare_native_sources(Path(os.environ["UI26_NATIVE_ROOT"])))'
[[ $(cat "$stage/logs/patch.exit") = 0 ]] || exit 1
if [[ ${UI26_STAGE_ONLY:-0} = 1 ]]; then
  printf 'Collected candidate staged at %s; no acceptance gates executed.\n' "$stage"
  exit 0
fi
run identity tests/integration/ui26/native_checks.py identity --original "$stage/native-original" --patched "$stage/native-patched" --output "$stage/lab/.local/native-evidence/identity"
run approval tests/integration/ui26/native_checks.py approval --original "$stage/native-original" --patched "$stage/native-patched" --output "$stage/lab/.local/native-evidence/approval"
run native-host tests/integration/ui26/native_host_checks.py -v
run brief-regression -m unittest discover -s .local/backend/core/tests -t .local/backend/core -p test_tool_brief.py -v
run retired-source -m unittest discover -s .local/backend/core/tests -p test_ui26_mimi_today_brief.py -v
run common -m unittest discover -s tests/integration/ui26 -p 'test_*.py' -v
# Preserve original owner failures; no skip/green subset replaces this common exit.
exit "$final_status"
