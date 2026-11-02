#!/usr/bin/env bash
# C0 runs locally on the selected Linux host. No SSH, install or provider send.
set -euo pipefail
[[ $# = 3 ]] || { echo 'usage: run-collected.sh STAGE PYTHON CHROME' >&2; exit 64; }
stage=$1
runtime=$2
chrome=$3
[[ $stage = /* && -f $stage/candidate.json && -d $stage/native-patched ]] || exit 64
[[ -x $runtime && -x $chrome ]] || exit 64
out=$stage/lab/.local/collected-a8
[[ ! -e $out ]] || { echo 'new evidence directory required' >&2; exit 64; }
mkdir -m 700 "$out"
mkdir -m 700 "$out/logs" "$out/home" "$out/hermes"
cd "$stage/lab"
final_status=0
run() {
  local name=$1 status=0
  shift
  printf '%q ' "$@" > "$out/logs/$name.command"
  printf '\n' >> "$out/logs/$name.command"
  env -i PATH="$PATH" LANG=C.UTF-8 HOME="$out/home" HERMES_HOME="$out/hermes" \
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$stage/backend:$stage/backend/core:$stage/lab" \
    UI26_NATIVE_ROOT="$stage/native-patched" UI26_NATIVE_ORIGINAL="$stage/native-original" \
    UI26_PYTHON="$runtime" CHROME_BIN="$chrome" UI26_EVIDENCE_DIR="$out/$name-evidence" \
    "$@" > "$out/logs/$name.log" 2>&1 || status=$?
  printf '%s\n' "$status" > "$out/logs/$name.exit"
  printf '%s=%s\n' "$name" "$status"
  [[ $status = 0 ]] || final_status=1
}
# Focus on the new shared boundary. Original Linux U07/U11/U22/brief receipts
# retain their fixed baselines; this script does not rerun them for prose moves.
run shared-asr "$runtime" -s tests/integration/ui26/native_asr_checks.py -v
run inherited-fd-local-leaf "$runtime" -s tests/integration/ui26/credential_handle_check.py
run asr-browser node tests/integration/ui26/asr-browser-check.mjs
# Existing full-native assertions, unchanged, including the retained U13 red gate.
run full-native-browser node tests/integration/ui26/native-browser-check.mjs
exit "$final_status"
