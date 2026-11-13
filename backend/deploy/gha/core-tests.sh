# Run new-code Core tests with owned-session teardown before temporary cleanup.
set -euo pipefail
: "${SRC_REV:?SRC_REV required}" "${SRC_TGZ:?SRC_TGZ required}"
[ -f "$SRC_TGZ" ]
REL=
CHILD=
SUPERVISION=
CANCEL=15
cleanup() {
  status=$?
  trap - EXIT
  trap '' HUP INT TERM
  if [ -n "$SUPERVISION" ] && [ ! -f "$REL/idle" ]; then
    # A file request avoids signalling a PID that may already have been reaped.
    printf '%s\n' "$CANCEL" > "$REL/cancel.tmp"
    mv "$REL/cancel.tmp" "$REL/cancel"
  fi
  if [ -n "$CHILD" ]; then
    wait "$CHILD" || true
  fi
  if [ -n "$REL" ]; then
    if [ -z "$SUPERVISION" ] || [ -f "$REL/idle" ]; then
      rm -rf -- "$REL" || { [ "$status" -ne 0 ] || status=1; }
    else
      echo "UNVERIFIED: owned users unresolved; retained $REL" >&2
      [ "$status" -ne 0 ] || status=1
    fi
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'CANCEL=1; exit 129' HUP
trap 'CANCEL=2; exit 130' INT
trap 'CANCEL=15; exit 143' TERM
umask 077
REL=$(mktemp -d /var/tmp/gha/core-tests.XXXXXXXXXX)
REL=$(cd "$REL" && pwd -P)
mkdir "$REL/source"
tar -xzf "$SRC_TGZ" -C "$REL/source"
[ -d "$REL/source/core" ]
# The supervisor and shell stay outside the test tree during the idle probe.
cd /
SUPERVISION=yes
CORE_TESTS_TREE="$REL" PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 - <<'PY' &
import importlib.util
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

root = Path(os.environ['CORE_TESTS_TREE'])
spec = importlib.util.spec_from_file_location('checkout', root/'source/.github/scripts/ci_job_checkout.py')
checkout = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checkout)
original_identity = checkout.identity(root)
cancelled = 0

def cancel(signum, frame):
    global cancelled
    cancelled = signum

for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, cancel)

status = 1
leader = None
teardown_error = None
reader, writer = os.pipe()
try:
    env = dict(os.environ, PYTHONPATH=f'{root}/source/core:{root}/source')
    with (root/'core-tests.log').open('w') as log:
        # LEADER reserves its session/group identity until we explicitly reap it.
        # Never poll/wait it before the final group signal, including on failure.
        leader = subprocess.Popen(
            [sys.executable, '-c', checkout.LEADER, str(writer),
             '/usr/bin/python3', '-m', 'unittest', 'discover', '-s', 'tests', '-t', '.'],
            cwd=root/'source/core', env=env, stdout=log, stderr=log,
            pass_fds=(writer,), start_new_session=True)
        os.close(writer)
        writer = None
        while True:
            if (root/'cancel').exists():
                cancelled = int((root/'cancel').read_text().strip())
            if cancelled:
                status = 128 + cancelled
                break
            ready, _, _ = select.select([reader], [], [], 0.1)
            if ready:
                value = os.read(reader, 64).strip()
                if not value:
                    raise RuntimeError('test_leader_exited_without_result')
                result = int(value)
                status = result if result >= 0 else 128 - result
                break
finally:
    if writer is not None:
        os.close(writer)
    if leader is not None:
        # The unreaped leader pins the PGID across TERM grace and KILL. Only
        # this newly created session is signalled. Escaped users are checked below.
        try:
            os.killpg(leader.pid, signal.SIGTERM)
            time.sleep(1)
            os.killpg(leader.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as error:
            teardown_error = error
        try:
            leader.wait(timeout=5)
        except subprocess.TimeoutExpired as error:
            teardown_error = error
    os.close(reader)

try:
    if teardown_error is not None:
        raise RuntimeError('owned_session_teardown_unresolved')
    # Allow killed descendants to release descriptors and be reaped by their
    # parent or OS. Visibility failure or surviving escaped users retain the tree.
    deadline = time.monotonic() + 5
    while True:
        try:
            checkout.assert_idle(root)
            break
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.1)
    if checkout.identity(root) != original_identity:
        raise RuntimeError('test_tree_identity_changed')
    (root/'idle').write_text('owned session stopped; resource probe passed\n')
except Exception as error:
    print(f'UNVERIFIED: cleanup retained {root}: {error}', file=sys.stderr)
    if status == 0:
        status = 1
sys.exit(status)
PY
CHILD=$!
status=0
wait "$CHILD" || status=$?
CHILD=
if [ -f "$REL/core-tests.log" ]; then
  tail -3 "$REL/core-tests.log" || true
  awk '/^FAIL: /{p=1} p&&/^(ERROR: |-{20,}$)/&&!/^FAIL: /{if(seen++)p=0} p{print; if(++lines==60)exit}' "$REL/core-tests.log" || true
fi
exit "$status"
