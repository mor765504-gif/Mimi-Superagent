#!/usr/bin/env bash
# Usage: ASSISTHUB_HOST=... ASSISTHUB_SSH_PORT=... \
#   ASSISTHUB_TEST_PGSERVICE=... ASSISTHUB_TEST_PYTHON=/absolute/python \
#   attendance/deploy/test-isolated.sh --authorized TEST_CHECKOUT
# TEST_CHECKOUT is the repo or attendance root; only its committed HEAD is tested.
# --authorized acknowledges separate permission for SSH and temporary DB writes.
# The host must provide a direct (not pooled) test libpq service and psycopg in
# the selected interpreter. No secret files are loaded or printed here.
# bash 3.2 compatible; never calls deploy.sh or a production migration CLI.
set -euo pipefail
umask 077
fail() { echo "$*" >&2; exit 2; }
: "${ASSISTHUB_HOST:?ASSISTHUB_HOST must be explicitly provided}"
: "${ASSISTHUB_SSH_PORT:?ASSISTHUB_SSH_PORT must be explicitly provided}"
[[ $# == 2 && $1 == --authorized ]] || fail "usage: $0 --authorized TEST_CHECKOUT (separate authorization required)"
: "${ASSISTHUB_TEST_PGSERVICE:?ASSISTHUB_TEST_PGSERVICE must be explicitly provided}"
: "${ASSISTHUB_TEST_PYTHON:?ASSISTHUB_TEST_PYTHON must be explicitly provided}"
HOST=$ASSISTHUB_HOST
PORT=$ASSISTHUB_SSH_PORT
SERVICE=$ASSISTHUB_TEST_PGSERVICE
PY=$ASSISTHUB_TEST_PYTHON
[[ $HOST =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.@:-]*$ ]] || fail 'invalid ASSISTHUB_HOST'
[[ $PORT =~ ^[0-9]+$ && ${#PORT} -le 5 ]] || fail 'invalid ASSISTHUB_SSH_PORT'
[[ $((10#$PORT)) -ge 1 && $((10#$PORT)) -le 65535 ]] || fail 'invalid ASSISTHUB_SSH_PORT'
[[ $SERVICE =~ ^[a-zA-Z0-9_][a-zA-Z0-9_-]*$ ]] || fail 'invalid ASSISTHUB_TEST_PGSERVICE'
[[ $PY =~ ^/[a-zA-Z0-9_./-]+$ ]] || fail 'ASSISTHUB_TEST_PYTHON must be an absolute interpreter path'
RUNNER="$(cd "$(dirname "$0")" && pwd)/tests/isolated_runner.py"
[[ -f $RUNNER ]] || fail 'missing isolated_runner.py'
CHECKOUT=$(cd "$2" && pwd)
if [[ -d $CHECKOUT/attendance/extractor ]]; then
  CHECKOUT=$CHECKOUT/attendance
fi
[[ -d $CHECKOUT/extractor/tests ]] || fail 'TEST_CHECKOUT must contain extractor/tests'
REPO=$(git -C "$CHECKOUT" rev-parse --show-toplevel)
PREFIX=$(git -C "$CHECKOUT" rev-parse --show-prefix)
SHA=$(git -C "$CHECKOUT" rev-parse HEAD)
TREE=$SHA
[[ -z $PREFIX ]] || TREE=$SHA:${PREFIX%/}
TMP=$(mktemp -d "${TMPDIR:-/tmp}/assisthub-gd-local.XXXXXXXX")
REMOTE=
BEFORE=
SSH=(ssh -p "$PORT" -o BatchMode=yes "$HOST")

cleanup() {
  local rc=$? after
  trap - EXIT
  set +e
  if [[ -n $REMOTE ]]; then
    "${SSH[@]}" "rm -rf -- '$REMOTE'"
    if [[ $? != 0 ]]; then echo 'remote test checkout cleanup failed' >&2; rc=1; fi
  fi
  if [[ -n $BEFORE ]]; then
    after=$("${SSH[@]}" 'readlink /opt/assisthub/attendance/current')
    if [[ $? != 0 || $after != "$BEFORE" ]]; then
      echo 'current pointer changed or could not be verified' >&2
      rc=1
    fi
  fi
  rm -rf -- "$TMP"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Verify the archived snapshot, not merely a possibly dirty fixture on disk.
git -C "$REPO" archive --format=tar "$TREE" -- . \
  ':(glob,exclude)**/._*' ':(exclude)._*' > "$TMP/checkout.tar"
tar -tf "$TMP/checkout.tar" > "$TMP/manifest"
REQUIRED=(moodle/fixtures/hash_fixture.json)
for fixture in "${REQUIRED[@]}"; do
  found=false
  while IFS= read -r entry; do
    [[ $entry != "$fixture" ]] || found=true
  done < "$TMP/manifest"
  $found || fail "missing required archived fixture: $fixture"
done
while IFS= read -r entry; do
  case "/$entry" in */._*) fail 'archive contains forbidden macOS AppleDouble entry' ;; esac
done < "$TMP/manifest"

BEFORE=$("${SSH[@]}" 'readlink /opt/assisthub/attendance/current')
[[ -n $BEFORE ]] || fail 'cannot observe current pointer before isolated test'
candidate=$("${SSH[@]}" 'mktemp -d /tmp/assisthub-gd.XXXXXXXXXXXXXXXX')
[[ $candidate =~ ^/tmp/assisthub-gd\.[a-zA-Z0-9]{16}$ ]] || fail 'invalid remote temporary checkout'
REMOTE=$candidate
SCHEMA=attendance_gd_$(printf '%s' "${REMOTE##*.}" | tr '[:upper:]' '[:lower:]')
scp -P "$PORT" -o BatchMode=yes "$TMP/checkout.tar" "$RUNNER" "$HOST:$REMOTE/"
printf -v command 'bash -s -- %q %q %q %q' "$REMOTE" "$SCHEMA" "$SERVICE" "$PY"
echo "isolated test baseline: $SHA; schema: $SCHEMA"
"${SSH[@]}" "$command" <<'REMOTE_SCRIPT'
set -euo pipefail
umask 077
checkout=$1
schema=$2
service=$3
python=$4
created=false
export PGSERVICE=$service
# Override ambient production routes, startup SQL and password variables.
unset PGHOST PGHOSTADDR PGPORT PGDATABASE PGUSER PGPASSWORD DATABASE_URL ATTENDANCE_DATABASE_URL
unset ATTENDANCE_TEST_DATABASE_URL ASSISTHUB_SPOOL_DIR
export PGOPTIONS="-c search_path=$schema"
export ATTENDANCE_TEST_DATABASE_URL="service=$service"
export PYTHONDONTWRITEBYTECODE=1

cleanup_schema() {
  rc=$?
  trap - EXIT
  set +e
  if $created; then
    psql -X -v ON_ERROR_STOP=1 -c "DROP SCHEMA \"$schema\" CASCADE;"
    if [[ $? != 0 ]]; then echo 'temporary schema cleanup failed' >&2; rc=1; fi
  fi
  exit "$rc"
}
trap cleanup_schema EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cd "$checkout"
tar -xf checkout.tar
[[ -f moodle/fixtures/hash_fixture.json ]] || { echo 'missing moodle/fixtures/hash_fixture.json' >&2; exit 2; }
[[ -x $python ]] || { echo 'test interpreter unavailable' >&2; exit 2; }
"$python" -c 'import psycopg'  # dependency preflight before DB writes
psql -X -v ON_ERROR_STOP=1 -c "CREATE SCHEMA \"$schema\";"
created=true
export PYTHONPATH="$checkout/extractor"
"$python" "$checkout/isolated_runner.py" "$checkout" "$schema"
REMOTE_SCRIPT
