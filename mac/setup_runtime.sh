#!/bin/sh
# Prepare Mimi's own runtime in a user-owned directory. SOURCE is a reviewed export.
set -eu
SOURCE=${1:?Usage: setup_runtime.sh EXPORTED_SOURCE [KERNEL_SOURCE] [PYTHON]}
KERNEL=${2:-}
PYTHON=${3:-python3}
MIMI_ROOT=${MIMI_HOME:-"$HOME/Library/Application Support/Mimi"}
case "$SOURCE" in /*) ;; *) echo 'Use an absolute source path.' >&2; exit 2;; esac
[ -f "$SOURCE/backend/deploy/mimi_cli/mimi_harness.py" ] && [ -f "$SOURCE/frontend/server/app.py" ] || { echo 'Mimi harness or frontend missing from export.' >&2; exit 1; }
[ -z "$KERNEL" ] || [ -d "$KERNEL" ] || { echo 'Specified kernel source is missing.' >&2; exit 1; }
[ ! -e "$MIMI_ROOT/runtime" ] && [ ! -e "$MIMI_ROOT/config.json" ] && [ ! -e "$MIMI_ROOT/state" ] || { echo 'Existing Mimi data detected; preserve it and use status/update.' >&2; exit 1; }
umask 077
mkdir -p "$MIMI_ROOT"
"$PYTHON" -m venv "$MIMI_ROOT/runtime"
"$MIMI_ROOT/runtime/bin/python3" -m pip install -r "$SOURCE/requirements-convergence.txt"
set -- setup --state-root "$MIMI_ROOT/state" --frontend-root "$SOURCE/frontend" --config "$MIMI_ROOT/config.json"
if [ -n "$KERNEL" ]; then set -- "$@" --kernel-source "$KERNEL"; fi
PYTHONPATH="$SOURCE/backend:$SOURCE/backend/core" "$MIMI_ROOT/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness "$@"
printf '%s\n' 'Mimi setup complete. Open Mimi and configure your provider and model.'
