#!/bin/sh
# Prepare Mimi's own runtime in a user-owned directory. SOURCE is a reviewed export.
set -eu
SOURCE=${1:?Usage: setup_runtime.sh EXPORTED_SOURCE [KERNEL_SOURCE] [PYTHON]}
KERNEL=${2:-}
PYTHON=${3:-python3}
MIMI_ROOT=${MIMI_HOME:-"$HOME/Library/Application Support/Mimi"}
case "$MIMI_ROOT" in /*) ;; *) echo "MIMI_HOME must be an absolute path." >&2; exit 2;; esac
case "$SOURCE" in /*) ;; *) echo 'Use an absolute source path.' >&2; exit 2;; esac
[ -f "$SOURCE/backend/deploy/mimi_cli/mimi_harness.py" ] && [ -f "$SOURCE/frontend/server/app.py" ] || { echo 'Mimi harness or frontend missing from export.' >&2; exit 1; }
[ -z "$KERNEL" ] || [ -d "$KERNEL" ] || { echo 'Specified kernel source is missing.' >&2; exit 1; }
[ ! -e "$MIMI_ROOT/runtime" ] && [ ! -e "$MIMI_ROOT/config.json" ] && [ ! -e "$MIMI_ROOT/state" ] || { echo 'Existing Mimi data detected; preserve it and use status/update.' >&2; exit 1; }
umask 077
mkdir -p "$MIMI_ROOT"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3.11-3.13 is required; install it or pass its path as the third argument." >&2; exit 1
fi
if ! "$PYTHON" -c 'import sys; assert (3,11) <= sys.version_info[:2] < (3,14)' 2>/dev/null; then
  echo "Python 3.11-3.13 is required; pass a compatible interpreter as the third argument." >&2; exit 1
fi
"$PYTHON" -m venv "$MIMI_ROOT/runtime" || { echo 'Could not create Mimi private venv; install Python venv support.' >&2; exit 1; }
"$MIMI_ROOT/runtime/bin/python3" -m pip install -r "$SOURCE/requirements-convergence.txt"
set -- setup --state-root "$MIMI_ROOT/state" --frontend-root "$SOURCE/frontend" --config "$MIMI_ROOT/config.json"
if [ -n "$KERNEL" ]; then set -- "$@" --kernel-source "$KERNEL"; fi
if [ -n "${MIMI_KERNEL_ARCHIVE:-}" ]; then
  case "$MIMI_KERNEL_ARCHIVE" in /*) ;; *) echo 'MIMI_KERNEL_ARCHIVE must be an absolute path.' >&2; exit 2;; esac
  [ -f "$MIMI_KERNEL_ARCHIVE" ] || { echo 'Local kernel archive not found.' >&2; exit 1; }
  PYTHONPATH="$SOURCE/backend:$SOURCE/backend/core" "$MIMI_ROOT/runtime/bin/python3" -c 'import os,sys; from pathlib import Path; from deploy.mimi_cli import mimi_harness as h; h.ARCHIVE_URL=Path(os.environ["MIMI_KERNEL_ARCHIVE"]).resolve(strict=True).as_uri(); sys.argv=["mimi_harness",*sys.argv[1:]]; sys.exit(h.main())' "$@"
else
  PYTHONPATH="$SOURCE/backend:$SOURCE/backend/core" "$MIMI_ROOT/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness "$@"
fi
# Read the required dependency list from the digest-verified kernel itself.
"$MIMI_ROOT/runtime/bin/python3" - "$MIMI_ROOT/state/kernel/pyproject.toml" "$MIMI_ROOT/runtime/hermes-requirements.txt" <<'PYDEPS'
import pathlib, sys, tomllib
metadata = tomllib.loads(pathlib.Path(sys.argv[1]).read_text())
project = metadata['project']
# The native API server imports aiohttp; reuse its exact upstream pin.
aiohttp = [item for item in project['optional-dependencies']['homeassistant'] if item.startswith('aiohttp==')]
if len(aiohttp) != 1:
    raise SystemExit('Pinned kernel aiohttp dependency missing; check kernel metadata.')
pathlib.Path(sys.argv[2]).write_text('\n'.join(project['dependencies'] + aiohttp) + '\n')
PYDEPS
if ! "$MIMI_ROOT/runtime/bin/python3" -m pip install -r "$MIMI_ROOT/runtime/hermes-requirements.txt" -r "$SOURCE/requirements-convergence.txt"; then
  echo "Dependency installation failed. Check network and Python version, then rerun: $MIMI_ROOT/runtime/bin/python3 -m pip install -r $MIMI_ROOT/runtime/hermes-requirements.txt -r $SOURCE/requirements-convergence.txt" >&2; exit 1
fi
printf '%s\n' 'Mimi setup complete. Open Mimi and configure your provider and model.'
