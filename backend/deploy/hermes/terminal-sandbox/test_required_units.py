"""Real Bash setup tail with temporary service/SSH/gateway fixtures, not live services."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
UNITS = (
    'srv-mimi-sandbox.mount',
    'home-hermes-.hermes-cache-documents-sandbox.mount',
    'mimi-sandbox-sshd.service',
)
LEGACY_GATE = 'systemctl is-active "$mount_unit" "$media_unit" mimi-sandbox-sshd.service'
FIXED_GATE = 'check_required_units "$mount_unit" "$media_unit" mimi-sandbox-sshd.service || exit 1'


class RequiredUnitsTests(unittest.TestCase):
    def run_tail(self, states, legacy=False):
        setup = (HERE / 'setup.sh').read_text()
        # Run the unchanged real main tail, excluding privileged installation.
        tail = setup.split('systemctl restart mimi-sandbox-sshd.service\n', 1)[1]
        tail = tail.split('\n}\n\nif [ "${BASH_SOURCE[0]}"', 1)[0]
        if legacy:
            tail = tail.replace(FIXED_GATE, LEGACY_GATE)
        with tempfile.TemporaryDirectory(prefix='mts1-required-units-') as d:
            root = Path(d)
            scripts = {
                # Model systemctl's any-active aggregate status and per-unit status.
                'systemctl': '''#!/bin/bash
set -eu
printf '%s\\n' "$*" >> "$MTS_SYSTEMCTL_LOG"
[ "$1" = is-active ] || exit 90
shift
quiet=0
if [ "${1:-}" = --quiet ]; then quiet=1; shift; fi
active=0
for unit in "$@"; do
  case "$unit" in
    srv-mimi-sandbox.mount) state=$MTS_MOUNT_STATE ;;
    home-hermes-.hermes-cache-documents-sandbox.mount) state=$MTS_MEDIA_STATE ;;
    mimi-sandbox-sshd.service) state=$MTS_SSHD_STATE ;;
    *) exit 91 ;;
  esac
  if [ "$state" = active ]; then active=1; fi
  if [ "$quiet" = 0 ]; then printf '%s\\n' "$state"; fi
done
if [ "$active" = 1 ]; then exit 0; else exit 3; fi
''',
                'runuser': '#!/bin/bash\nprintf "ssh\\n" >> "$MTS_DOWNSTREAM_LOG"\n',
                'gateway-fixture': '#!/bin/bash\nprintf "gateway\\n" >> "$MTS_DOWNSTREAM_LOG"\n',
                # macOS base64 lacks -w0; encoding is outside this gate test.
                'base64': '#!/bin/bash\n/bin/cat >/dev/null\nprintf fixture-payload\n',
            }
            for name, contents in scripts.items():
                path = root / name
                path.write_text(contents)
                path.chmod(0o755)
            script = root / 'main-tail.sh'
            script.write_text(
                'source "$1"\nmain() {\n'
                f'mount_unit={UNITS[0]}\nmedia_unit={UNITS[1]}\nkey=fixture-key\n'
                + tail + '\n}\nmain\n'
            )
            downstream = root / 'downstream'
            calls = root / 'systemctl-calls'
            env = dict(os.environ, PATH=d + os.pathsep + os.environ['PATH'],
                       MTS_MOUNT_STATE=states[0], MTS_MEDIA_STATE=states[1],
                       MTS_SSHD_STATE=states[2], MTS_SYSTEMCTL_LOG=str(calls),
                       MTS_DOWNSTREAM_LOG=str(downstream))
            result = subprocess.run(
                ['/bin/bash', '-c',
                 'set -euo pipefail; /bin/bash "$1" "$2"; gateway-fixture',
                 'test', str(script), str(HERE / 'setup.sh')],
                env=env, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, timeout=10,
            )
            return (result, calls.read_text().splitlines(),
                    downstream.read_text().splitlines() if downstream.exists() else [])

    def test_all_active_reaches_ssh_and_gateway(self):
        result, calls, downstream = self.run_tail(('active',) * 3)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [f'is-active --quiet {unit}' for unit in UNITS])
        self.assertEqual(downstream, ['ssh', 'gateway'])

    def test_each_inactive_or_failed_unit_blocks_ssh_and_gateway(self):
        for index, unit in enumerate(UNITS):
            for state in ('inactive', 'failed'):
                with self.subTest(unit=unit, state=state):
                    states = ['active'] * 3
                    states[index] = state
                    result, calls, downstream = self.run_tail(states)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(calls, [f'is-active --quiet {u}' for u in UNITS[:index + 1]])
                    self.assertEqual(downstream, [])

    def test_historical_aggregate_masks_each_inactive_or_failed_unit(self):
        for index, unit in enumerate(UNITS):
            for state in ('inactive', 'failed'):
                with self.subTest(unit=unit, state=state):
                    states = ['active'] * 3
                    states[index] = state
                    result, calls, downstream = self.run_tail(states, legacy=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(calls, ['is-active ' + ' '.join(UNITS)])
                    self.assertEqual(downstream, ['ssh', 'gateway'])


if __name__ == '__main__':
    unittest.main()
