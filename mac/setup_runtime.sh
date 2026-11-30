#!/bin/sh
# Prepare Mimi's own runtime in a user-owned directory. SOURCE is a reviewed export.
set -eu
# A hard interruption may leave an uncommitted venv. Discard only the named
# attempt, then rerun the original setup command. Never adopt an existing venv.
DISCARD=
if [ "${1:-}" = --discard-uncommitted ]; then
  DISCARD=${2:?Expected the attempt token printed by setup}
  shift 2
fi
SOURCE=${1:?Usage: setup_runtime.sh EXPORTED_SOURCE [KERNEL_SOURCE] [PYTHON]}
KERNEL=${2:-}
PYTHON=${3:-python3}
MIMI_ROOT=${MIMI_HOME:-"$HOME/Library/Application Support/Mimi"}
case "$MIMI_ROOT" in /*) ;; *) echo "MIMI_HOME must be an absolute path." >&2; exit 2;; esac
case "$SOURCE" in /*) ;; *) echo 'Use an absolute source path.' >&2; exit 2;; esac
BACKEND="$SOURCE"
[ ! -f "$SOURCE/backend/deploy/mimi_cli/mimi_harness.py" ] || BACKEND="$SOURCE/backend"
[ -f "$BACKEND/deploy/mimi_cli/mimi_harness.py" ] && [ -f "$SOURCE/frontend/server/app.py" ] || { echo 'Mimi harness or frontend missing from export.' >&2; exit 1; }
[ -z "$KERNEL" ] || [ -d "$KERNEL" ] || { echo 'Specified kernel source is missing.' >&2; exit 1; }
# The token is created exclusively inside a newly reserved runtime. It is not
# authority to remove config/state, a replaced runtime, or any other HOME data.
if [ -n "$DISCARD" ]; then
  case "$DISCARD" in *[!a-zA-Z0-9]*|'') echo 'Invalid attempt token.' >&2; exit 2;; esac
  [ ! -e "$MIMI_ROOT/config.json" ] && [ ! -L "$MIMI_ROOT/config.json" ] &&
  [ ! -e "$MIMI_ROOT/state" ] && [ ! -L "$MIMI_ROOT/state" ] &&
  [ ! -L "$MIMI_ROOT/runtime" ] &&
  [ -f "$MIMI_ROOT/runtime/.setup-owner.$DISCARD" ] &&
  [ ! -L "$MIMI_ROOT/runtime/.setup-owner.$DISCARD" ] &&
  [ ! -L "$MIMI_ROOT/runtime/.setup-uncommitted" ] &&
  [ -f "$MIMI_ROOT/runtime/.setup-uncommitted" ] &&
  [ "$(cat "$MIMI_ROOT/runtime/.setup-uncommitted")" = "$DISCARD" ] || {
    echo 'Uncommitted attempt does not match or user data exists; preserve it and use status/update.' >&2; exit 1;
  }
  rm -rf -- "$MIMI_ROOT/runtime"
  echo 'Uncommitted runtime discarded. Rerun the original setup command.'
  exit 0
fi
for name in runtime config.json state; do
  if [ -e "$MIMI_ROOT/$name" ] || [ -L "$MIMI_ROOT/$name" ]; then
    echo 'Existing Mimi data detected; preserve it and use status/update.' >&2
    echo 'For an interrupted uncommitted setup, use --discard-uncommitted with its printed attempt token and original source arguments, then rerun setup.' >&2
    exit 1
  fi
done
umask 077
mkdir -p "$MIMI_ROOT"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3.11-3.13 is required; install it or pass its path as the third argument." >&2; exit 1
fi
if ! "$PYTHON" -c 'import sys; assert (3,11) <= sys.version_info[:2] < (3,14)' 2>/dev/null; then
  echo "Python 3.11-3.13 is required; pass a compatible interpreter as the third argument." >&2; exit 1
fi
# mkdir is the exclusive reservation. Register cleanup before creating the
# venv so ordinary errors/signals leave the same setup command retryable.
mkdir "$MIMI_ROOT/runtime"
OWNER_FILE=$(mktemp "$MIMI_ROOT/runtime/.setup-owner.XXXXXXXX")
ATTEMPT=${OWNER_FILE##*.setup-owner.}
printf '%s\n' "$ATTEMPT" > "$MIMI_ROOT/runtime/.setup-uncommitted"
cleanup_uncommitted() {
  code=$?
  trap - EXIT HUP INT TERM
  if [ -n "$OWNER_FILE" ] && [ ! -L "$MIMI_ROOT/runtime" ] &&
     [ -f "$OWNER_FILE" ] && [ ! -L "$OWNER_FILE" ] &&
     [ ! -L "$MIMI_ROOT/runtime/.setup-uncommitted" ] &&
     [ "$(cat "$MIMI_ROOT/runtime/.setup-uncommitted" 2>/dev/null)" = "$ATTEMPT" ] &&
     [ ! -e "$MIMI_ROOT/config.json" ] && [ ! -L "$MIMI_ROOT/config.json" ] &&
     [ ! -e "$MIMI_ROOT/state" ] && [ ! -L "$MIMI_ROOT/state" ]; then
    rm -rf -- "$MIMI_ROOT/runtime"
    echo 'Uncommitted runtime removed. Fix the dependency error and rerun the original setup command.' >&2
  fi
  exit "$code"
}
trap cleanup_uncommitted EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
printf '%s\n' "Uncommitted setup attempt $ATTEMPT. After a hard interruption, use --discard-uncommitted $ATTEMPT with the original source arguments, then rerun setup." >&2
"$PYTHON" -m venv "$MIMI_ROOT/runtime" || { echo 'Could not create Mimi private venv; install Python venv support.' >&2; exit 1; }
"$MIMI_ROOT/runtime/bin/python3" -m pip install -r "$SOURCE/requirements-convergence.txt"
# Commit ownership before the harness can write persistent config/state. Later
# dependency failures retain that data and have the pip-only retry below.
rm -- "$OWNER_FILE" "$MIMI_ROOT/runtime/.setup-uncommitted"
OWNER_FILE=
trap - EXIT HUP INT TERM
set -- setup --state-root "$MIMI_ROOT/state" --frontend-root "$SOURCE/frontend" --config "$MIMI_ROOT/config.json"
if [ -n "$KERNEL" ]; then set -- "$@" --kernel-source "$KERNEL"; fi
if [ -n "${MIMI_KERNEL_ARCHIVE:-}" ]; then
  case "$MIMI_KERNEL_ARCHIVE" in /*) ;; *) echo 'MIMI_KERNEL_ARCHIVE must be an absolute path.' >&2; exit 2;; esac
  [ -f "$MIMI_KERNEL_ARCHIVE" ] || { echo 'Local kernel archive not found.' >&2; exit 1; }
  PYTHONPATH="$BACKEND:$BACKEND/core" "$MIMI_ROOT/runtime/bin/python3" -c 'import os,sys; from pathlib import Path; from deploy.mimi_cli import mimi_harness as h; h.ARCHIVE_URL=Path(os.environ["MIMI_KERNEL_ARCHIVE"]).resolve(strict=True).as_uri(); sys.argv=["mimi_harness",*sys.argv[1:]]; sys.exit(h.main())' "$@"
else
  PYTHONPATH="$BACKEND:$BACKEND/core" "$MIMI_ROOT/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness "$@"
fi
# Read the required dependency list from the digest-verified kernel itself.
# At this installation seam Mimi owns overlapping direct pins. Keep kernel
# extras/markers and all non-overlapping requirements; pip still resolves and
# enforces every package's transitive metadata (no dependency bypass).
"$MIMI_ROOT/runtime/bin/python3" - "$MIMI_ROOT/state/kernel/pyproject.toml" "$MIMI_ROOT/runtime/hermes-requirements.txt" "$SOURCE/requirements-convergence.txt" <<'PYDEPS'
import pathlib, sys, tomllib
try:
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
except ImportError:
    # pip is already bootstrapped in the private venv; no new bootstrap pin.
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name

metadata = tomllib.loads(pathlib.Path(sys.argv[1]).read_text())
project = metadata['project']
# The native API server imports aiohttp; reuse its exact upstream pin.
aiohttp = [item for item in project['optional-dependencies']['homeassistant']
           if canonicalize_name(Requirement(item).name) == 'aiohttp'
           and str(Requirement(item).specifier).startswith('==')]
if len(aiohttp) != 1:
    raise SystemExit('Pinned kernel aiohttp dependency missing; check kernel metadata.')
pins = {}
for line in pathlib.Path(sys.argv[3]).read_text().splitlines():
    line = line.split(' #', 1)[0].strip()
    if not line or line.startswith('#'):
        continue
    req = Requirement(line)
    specs = list(req.specifier)
    if req.url or len(specs) != 1 or specs[0].operator != '==' or '*' in specs[0].version:
        raise SystemExit(f'Mimi direct dependency must be an exact pin: {line}')
    if req.marker and not req.marker.evaluate():
        continue
    name = canonicalize_name(req.name)
    if name in pins and pins[name] != str(req.specifier):
        raise SystemExit(f'Conflicting Mimi direct pins: {name}')
    pins[name] = str(req.specifier)

requirements = []
for item in project['dependencies'] + aiohttp:
    req = Requirement(item)
    name = canonicalize_name(req.name)
    if name in pins:
        original = str(req)
        req.specifier = type(req.specifier)(pins[name])
        print(f'Mimi direct pin authority: {original} -> {req}', file=sys.stderr)
        item = str(req)
    requirements.append(item)
pathlib.Path(sys.argv[2]).write_text('\n'.join(requirements) + '\n')
PYDEPS
if ! "$MIMI_ROOT/runtime/bin/python3" -m pip install -r "$MIMI_ROOT/runtime/hermes-requirements.txt" -r "$SOURCE/requirements-convergence.txt"; then
  echo "Dependency installation failed. Check network and Python version, then rerun the dependency command printed below." >&2
  # Shell-safe quoting also covers apostrophes in the user-owned source path.
  "$MIMI_ROOT/runtime/bin/python3" - "$MIMI_ROOT/runtime/bin/python3" "$MIMI_ROOT/runtime/hermes-requirements.txt" "$SOURCE/requirements-convergence.txt" <<'PYRETRY' >&2
import shlex, sys
print(shlex.join([sys.argv[1], '-m', 'pip', 'install', '-r', sys.argv[2], '-r', sys.argv[3]]))
PYRETRY
  exit 1
fi
# Deliver pinned Cua Driver into Mimi's isolated runtime without manual PATH edits.
if [ "${MIMI_SKIP_CUA_DRIVER:-0}" != "1" ] && [ -f "$BACKEND/deploy/mimi_cli/cua_driver_bundle.py" ]; then
  set -- -m deploy.mimi_cli.cua_driver_bundle install --runtime-root "$MIMI_ROOT/runtime"
  if [ -n "${MIMI_CUA_DRIVER_ARCHIVE:-}" ]; then
    case "$MIMI_CUA_DRIVER_ARCHIVE" in /*) ;; *) echo 'MIMI_CUA_DRIVER_ARCHIVE must be an absolute path.' >&2; exit 2;; esac
    [ -f "$MIMI_CUA_DRIVER_ARCHIVE" ] || { echo 'Local Cua Driver archive not found.' >&2; exit 1; }
    set -- "$@" --archive "$MIMI_CUA_DRIVER_ARCHIVE"
  fi
  if [ -n "${MIMI_CUA_DRIVER_EXPECTED_SHA256:-}" ]; then
    set -- "$@" --expected-sha256 "$MIMI_CUA_DRIVER_EXPECTED_SHA256"
  fi
  if [ "${MIMI_CUA_DRIVER_ALLOW_UNSIGNED_TEST:-0}" = "1" ]; then
    set -- "$@" --allow-unsigned-test
  fi
  if ! PYTHONPATH="$BACKEND:$BACKEND/core" "$MIMI_ROOT/runtime/bin/python3" "$@" >/dev/null; then
    echo "Cua Driver installation failed. Check network or local archive, then rerun the command printed below." >&2
    "$MIMI_ROOT/runtime/bin/python3" - "$MIMI_ROOT/runtime/bin/python3" "$BACKEND" "$@" <<'PYCUARETRY' >&2
import shlex, sys
py, backend, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
print(f"PYTHONPATH={shlex.quote(backend + ':' + backend + '/core')} " + shlex.join([py, *rest]))
PYCUARETRY
    exit 1
  fi
  TOOLS_HELPER=""
  if [ -f "$SOURCE/mac/tools.py" ]; then
    TOOLS_HELPER="$SOURCE/mac/tools.py"
  elif [ -f "$(dirname "$0")/tools.py" ]; then
    TOOLS_HELPER="$(dirname "$0")/tools.py"
  fi
  if [ -n "$TOOLS_HELPER" ] && [ -x "$MIMI_ROOT/runtime/bin/cua-driver" ]; then
    "$MIMI_ROOT/runtime/bin/python3" "$TOOLS_HELPER" --home "$MIMI_ROOT" configure --tool "cua-driver=$MIMI_ROOT/runtime/bin/cua-driver" >/dev/null 2>&1 || true
  fi
fi
printf '%s\n' 'Mimi setup complete. Open Mimi and configure your provider and model.'
