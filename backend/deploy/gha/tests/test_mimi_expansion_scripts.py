"""Offline only: rebased synthetic filesystem, shell command fakes, no deploy/network."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / 'deploy/gha'
NAMES = ('core', 'school', 'attendance')

# Run the actual Bash control flow via stdin; only absolute host paths are rebased.
# All service/container/Python commands are functions, never real host commands.
FAKES = r'''
systemctl() {
  echo "systemctl $*" >> "$CALLS"
  case "$*" in
    'show assisthub-core --property=Requires --value') echo '';;
    'list-dependencies --reverse --plain --no-legend assisthub-core') printf '%s\n' "$REVERSE_UNITS";;
    'is-active --quiet assisthub-school') return 0;;
    'is-active --quiet inactive.service') return 3;;
  esac
  if [[ "$*" == 'is-active assisthub-core assisthub-api assisthub-drain'* &&
        "$*" == *'assisthub-school.service'* && "${FAIL_AT:-}" == dependent-inactive ]]; then return 3; fi
  if [[ "$*" == restart* && "${FAIL_AT:-}" == restart && ! -e "$ONCE" ]]; then touch "$ONCE"; return 9; fi
}
python3() {
  local code
  if [[ "${1:-}" != -c ]]; then code=$(cat); fi
  echo "python3 $*" >> "$CALLS"
  if [[ "${2:-}" == "${FAIL_AT:-never}" && ! -e "$ONCE" ]]; then touch "$ONCE"; return 9; fi
  case "${2:-}" in
    core-settings) printf '%s\n' "$FIX/var/lib/core.sqlite" "$FIX/run/core.sock" assisthub-core;;
    school-settings) printf '%s\n' "$FIX/var/lib/school" assisthub-school;;
    schema) echo 16;;
    core-backup) cp "$3" "$4";;
    core-probe) cp "$3" "$4";;
    core-freeze-backup) cp "$3" "$4";;
    school-patch) echo '{"plugins":{"enabled":["mimi_capabilities"]},"delegation":{"fallback_providers":[]}}' > "$3";;
    school-preflight)
      if [[ ! -e "$FIX/preflight-count" ]]; then
        touch "$FIX/preflight-count"
        echo 'preflight baseline' >> "$CALLS"
        printf '%s\n' "$BASELINE_PREFLIGHT"
        echo 'synthetic-private-diagnostic' >&2
        return "$BASELINE_RC"
      else
        echo 'preflight after' >> "$CALLS"
        printf '%s\n' "$AFTER_PREFLIGHT"
        echo 'synthetic-private-diagnostic' >&2
        return "$AFTER_RC"
      fi;;
    school-preflight-result|school-regression) "$REAL_PYTHON" "$@" <<< "$code";;
    school-logs) [[ "${FAIL_AT:-}" != plugin-error ]];;
    attendance-transport) [[ "${FAIL_AT:-}" != transport ]];;
  esac
}
runuser() (
  echo "runuser $*" >> "$CALLS"; shift 3
  if [[ "$1" == test && "${FAIL_AT:-}" == service-unreadable ]]; then return 9; fi
  if [[ "$1" == env ]]; then shift; while [[ "$1" == *=* ]]; do export "$1"; shift; done; fi
  if [[ "$1" == python3 && "${2:-}" == -c && "${FAIL_AT:-}" == service-import ]]; then return 9; fi
  "$@"
)
docker() {
  echo "docker $*" >> "$CALLS"
  case "$*" in
    'inspect --format={{.Image}} assisthub-moodle') echo sha256:synthetic;;
    'inspect --format={{.Config.Image}} assisthub-moodle') echo moodle-moodle-collector;;
    'inspect --format={{.State.Health.Status}} assisthub-moodle') echo healthy;;
    *com.docker.compose.project*) echo moodle;;
    *com.docker.compose.service*) echo moodle-collector;;
  esac
  if [[ "$*" == *'up -d'* && "${FAIL_AT:-}" == compose-up && ! -e "$ONCE" ]]; then touch "$ONCE"; return 9; fi
}
journalctl() { echo "journalctl $*" >> "$CALLS"; echo 'synthetic log'; }
systemd-run() { echo "systemd-run $*" >> "$CALLS"; [[ "${FAIL_AT:-}" != migrate ]]; }
sleep() { echo "sleep $*" >> "$CALLS"; }
id() { echo 0; }
chown() { echo "chown $*" >> "$CALLS"; }
chmod() {
  echo "chmod $*" >> "$CALLS"
  if [[ "$1" == -R && "$2" == u=rwX,go=rX ]]; then command chmod "$@"; fi
}
df() { printf 'Filesystem 1K-blocks Used Available Use%% Mounted\nfake 9000000 1 8000000 1%% /\n'; }
readlink() { echo "readlink $*" >> "$CALLS"; (cd "$2" && pwd -P); }
mv() {
  echo "mv $*" >> "$CALLS"
  if [[ "$1" == -T ]]; then shift; "$REAL_PYTHON" -c 'import os,sys; os.replace(sys.argv[1],sys.argv[2])' "$@"
  else command mv -f "$@"; fi
}
tar() {
  echo "tar $*" >> "$CALLS"
  local dest=''; while (( $# )); do
    if [[ "$1" == -C ]]; then dest=$2; shift 2; break; fi; shift
  done
  for subtree in "$@"; do cp -R "$PAYLOAD/$subtree" "$dest/"; done
}
'''


def source(name):
    return (SCRIPTS / f'mimi-expansion-{name}.sh').read_text()


def block(name, label):
    text = source(name)
    match = re.search(r'<<\x27PY\x27\n# ' + re.escape(label) + r'\n(.*?)\nPY', text, re.S)
    if not match:
        raise AssertionError(f'missing executable Python block {label}')
    return match.group(1)


class Scripts(unittest.TestCase):
    def drive(self, name, fail='', rev='abcdef123456', existing=False, *,
              baseline=None, after=None, baseline_rc=None, after_rc=None,
              reverse='assisthub-school.service', installed_plugin=False):
        default = ('PASS config.parse\nPASS plugins.mimi_capabilities_enabled\n'
                   'PASS plugins.mimi_capabilities_mount')
        baseline = default if baseline is None else baseline
        after = default if after is None else after
        if baseline_rc is None:
            baseline_rc = int(bool(re.search(r'(?m)^(MISSING|FAIL) ', baseline)))
        if after_rc is None:
            after_rc = int(bool(re.search(r'(?m)^(MISSING|FAIL) ', after)))
        with tempfile.TemporaryDirectory(prefix='mimi-offline-') as tmp:
            p = Path(tmp)
            for d in ('opt/assisthub-lean/releases/old', 'opt/assisthub/attendance/releases/old',
                      'opt/assisthub/moodle/gateway', 'var/lib/school/plugins/existing',
                      'var/lib', 'root/runcaihub-backups', 'payload/attendance/moodle/gateway',
                      'payload/attendance/extractor/attendance',
                      'payload/deploy/hermes/plugins/mimi_capabilities', 'payload/core/assisthub_core',
                      'payload/adapters/secretary_school', 'payload/ops', 'payload/sre'):
                (p/d).mkdir(parents=True, exist_ok=True)
            for base in ('opt/assisthub-lean', 'opt/assisthub/attendance'):
                (p/base/'current').symlink_to(p/base/'releases/old')
            (p/'var/lib/core.sqlite').write_text('synthetic database')
            (p/'var/lib/school/config.yaml').write_text('{"preserve":"original"}')
            (p/'var/lib/school/config.yaml').chmod(0o600)
            (p/'var/lib/school/plugins/existing/plugin.yaml').write_text('original')
            if installed_plugin:
                old_plugin = p/'var/lib/school/plugins/mimi_capabilities'
                old_plugin.mkdir()
                (old_plugin/'__init__.py').write_text('# original plugin')
            (p/'opt/assisthub/moodle/compose.yaml').write_text('original compose')
            (p/'payload/attendance/moodle/compose.yaml').write_text('new compose')
            for file in ('package.json','entrypoint.sh','collector.mjs','assignment_titles.mjs',
                         'calendar.mjs','attendance_helpers.mjs','attendance_capture.mjs',
                         'attendance_watch.mjs','login_monitor.mjs','lean_spool.mjs','lean_mapping.mjs',
                         'Dockerfile','gateway/auth.mjs','gateway/cookie_jar.mjs','gateway/transport.mjs',
                         'gateway/contracts.mjs','gateway/cli.mjs','gateway/catalog.mjs','gateway/content.mjs',
                         'gateway/assignment.mjs','gateway/files.mjs','gateway/changes.mjs','gateway/sync_bridge.mjs'):
                (p/'payload/attendance/moodle'/file).write_text('synthetic')
            (p/'payload/attendance/extractor/attendance/__main__.py').write_text('migrate')
            (p/'payload/deploy/hermes/plugins/mimi_capabilities/plugin.yaml').write_text('name: mimi_capabilities')
            (p/'payload/deploy/hermes/plugins/mimi_capabilities/__init__.py').write_text('def register(): pass')
            (p/'payload/core/assisthub_core/server.py').write_text('# synthetic entry')
            (p/'payload/adapters/secretary_school/core_runtime.py').write_text('# synthetic entry')
            # Reproduce umask 077 source modes, including an executable that must stay executable.
            for path in (p/'payload').rglob('*'):
                path.chmod(0o700 if path.is_dir() else 0o600)
            (p/'payload/attendance/moodle/entrypoint.sh').chmod(0o700)
            (p/'archive.tgz').touch()
            if existing:
                base = 'opt/assisthub/attendance' if name == 'attendance' else 'opt/assisthub-lean'
                suffix = '-school' if name == 'school' else ''
                (p/base/'releases'/f'{rev}-mimi-expansion{suffix}').mkdir()
            text = source(name)
            for prefix in ('/opt/', '/var/lib/', '/root/', '/run/', '/etc/', '/home/'):
                text = text.replace(prefix, str(p)+prefix)
            env = dict(os.environ, FIX=str(p), CALLS=str(p/'calls'), ONCE=str(p/'once'),
                       PAYLOAD=str(p/'payload'), SRC_REV=rev, SRC_TGZ=str(p/'archive.tgz'),
                       FAIL_AT=fail, PYTHONDONTWRITEBYTECODE='1', REAL_PYTHON=sys.executable,
                       BASELINE_PREFLIGHT=baseline, AFTER_PREFLIGHT=after,
                       BASELINE_RC=str(baseline_rc), AFTER_RC=str(after_rc), REVERSE_UNITS=reverse)
            result = subprocess.run(['bash', '-s'], input=FAKES+'\n'+text, env=env,
                                    text=True, capture_output=True, timeout=15)
            calls = (p/'calls').read_text() if (p/'calls').exists() else ''
            state = {'core': str((p/'opt/assisthub-lean/current').resolve()),
                     'attendance': str((p/'opt/assisthub/attendance/current').resolve()),
                     'school_config': (p/'var/lib/school/config.yaml').read_text(),
                     'compose': (p/'opt/assisthub/moodle/compose.yaml').read_text(),
                     'failed_core': bool(list(p.glob('root/runcaihub-backups/*/failed-core/core.sqlite'))),
                     'plugin_present': (p/'var/lib/school/plugins/mimi_capabilities').exists()}
            state['plugin_source'] = ((p/'var/lib/school/plugins/mimi_capabilities/__init__.py').read_text()
                                      if state['plugin_present'] else None)
            state['release_modes'] = {
                str(path.relative_to(p)): path.stat().st_mode & 0o777
                for base in ('opt/assisthub-lean/releases', 'opt/assisthub/attendance/releases')
                for path in (p/base).rglob('*') if 'mimi-expansion' in str(path)
            }
            state['release_directories'] = {
                str(path.relative_to(p))
                for base in ('opt/assisthub-lean/releases', 'opt/assisthub/attendance/releases')
                for path in (p/base).rglob('*') if path.is_dir() and 'mimi-expansion' in str(path)
            }
            state['backup_modes'] = [path.stat().st_mode & 0o777
                                     for path in (p/'root/runcaihub-backups').iterdir()]
            state['config_mode'] = (p/'var/lib/school/config.yaml').stat().st_mode & 0o777
            state['backup_file_modes'] = [
                path.stat().st_mode & 0o777
                for pattern in ('*/previous-*', '*/config.yaml')
                for path in (p/'root/runcaihub-backups').glob(pattern)
            ]

            return result, calls, state

    def test_bash_syntax(self):
        for name in NAMES:
            with self.subTest(name=name):
                r = subprocess.run(['bash', '-n', str(SCRIPTS/f'mimi-expansion-{name}.sh')], capture_output=True)
                self.assertEqual(r.returncode, 0, r.stderr.decode())

    def test_traps_strict_mode_secret_and_scope(self):
        for name in NAMES:
            with self.subTest(name=name):
                s = source(name)
                self.assertIn('set -eEuo pipefail', s)
                self.assertRegex(s, r"trap .* ERR")
                self.assertIn('/root/runcaihub-backups/', s)
                self.assertNotRegex(s, r'(?i)(?:key|token|password)\s*=\s*[\x27\x22]?[A-Za-z0-9_-]{16,}')
                self.assertNotRegex(s, r'\b(?:ssh|scp|curl|wget)\b|set -x')
                self.assertNotIn('ATTENDANCE_CALENDAR_SOURCE=', s)

    def test_release_permissions_after_unpack_and_before_service_precheck(self):
        for name in NAMES:
            with self.subTest(name=name):
                s = source(name)
                permissions = s.index('chmod -R u=rwX,go=rX "$NEW"')
                self.assertLess(s.index('tar -xzf'), permissions)
                self.assertLess(s.index('mv "$NEW.tmp'), permissions)
                self.assertLess(permissions, s.index('step SERVICE_READABILITY'))
                self.assertIn('chown -R root:root "$NEW"', s)
                self.assertIn('umask 077', s)
                self.assertIn('install -d -m 0700 "$BK"', s)
                self.assertNotRegex(s, r'chmod -R [^\n]*"\$BK')

    def test_service_precheck_precedes_freeze_or_mutation(self):
        entries = {'core': ('adapters/secretary_school/core_runtime.py', 'core/assisthub_core/server.py'),
                   'school': ('deploy/hermes/plugins/mimi_capabilities/__init__.py',),
                   'attendance': ('extractor/attendance/__main__.py', 'moodle/Dockerfile')}
        imports = {'core': ('adapters.secretary_school.core_runtime', 'assisthub_core.server'),
                   'school': ('mimi_capabilities',), 'attendance': ('attendance.__main__',)}
        users = {'core': '"$CORE_USER"', 'school': '"$SCHOOL_USER"', 'attendance': 'assisthub'}
        for name in NAMES:
            with self.subTest(name=name):
                s = source(name)
                start = s.index('step SERVICE_READABILITY')
                boundary = s.index('step FREEZE' if name == 'core' else 'MUTATED=1')
                check = s[start:boundary]
                for entry in entries[name]:
                    self.assertIn(f'runuser -u {users[name]} -- test -r "$NEW/{entry}"', check)
                self.assertIn('python3 -c', check)
                # python -c otherwise puts cwd before the candidate PYTHONPATH.
                self.assertIn('sys.path = [p for p in sys.path if p]', check)
                for module in imports[name]:
                    self.assertIn('import '+module, check)
                self.assertIn('PYTHONPATH="$NEW', check)
                self.assertIn('exit 1', check)

    def test_service_precheck_failure_exits_without_stop_switch_or_rollback(self):
        for name in NAMES:
            for fail in ('service-unreadable', 'service-import'):
                with self.subTest(name=name, fail=fail):
                    r, calls, state = self.drive(name, fail)
                    self.assertNotEqual(r.returncode, 0, r.stdout+r.stderr)
                    self.assertIn('ABORT', r.stdout+r.stderr)
                    self.assertNotIn('ROLLBACK', r.stdout+r.stderr)
                    self.assertNotIn('systemctl stop', calls)
                    self.assertNotIn('systemctl restart', calls)
                    self.assertNotIn('systemd-run', calls)
                    self.assertNotIn('compose build', calls)
                    self.assertNotIn('up -d', calls)
                    self.assertNotIn('current.new', calls)
                    self.assertTrue(state['core'].endswith('/old'))
                    self.assertTrue(state['attendance'].endswith('/old'))
                    self.assertIn('original', state['school_config'])
                    self.assertFalse(state['plugin_present'])
                    self.assertEqual(state['compose'], 'original compose')

    def test_release_modes_and_private_backup_modes(self):
        for name in NAMES:
            with self.subTest(name=name):
                r, calls, state = self.drive(name)
                self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
                self.assertTrue(state['release_modes'])
                for path, mode in state['release_modes'].items():
                    expected = 0o755 if path in state['release_directories'] or path.endswith('entrypoint.sh') else 0o644
                    self.assertEqual(mode, expected, path)
                self.assertEqual(state['backup_modes'], [0o700])
                self.assertTrue(state['backup_file_modes'])
                self.assertTrue(all(mode == 0o600 for mode in state['backup_file_modes']))
                self.assertEqual(state['config_mode'], 0o600)

    def test_success_and_backups_before_switch(self):
        for name in NAMES:
            with self.subTest(name=name):
                r, calls, _ = self.drive(name)
                self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
                self.assertIn('VERIFY', r.stdout)
                self.assertLess(r.stdout.index('BACKUP'), r.stdout.index('SWITCH'))
                self.assertNotIn('ROLLBACK', r.stdout)
                if name != 'school':
                    self.assertIn('current.new', calls)
                if name == 'core':
                    self.assertIn('core-probe', calls)
                    self.assertIn('schema-probe.sqlite', calls)
                    self.assertIn('core-freeze-backup', calls)

    def test_restart_and_switch_failures_rollback(self):
        for name, fail in (('core','restart'), ('school','restart'), ('attendance','compose-up')):
            with self.subTest(name=name):
                r, calls, state = self.drive(name, fail)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('ROLLBACK', r.stdout+r.stderr)
                if name == 'school':
                    self.assertIn('original', state['school_config'])
                else:
                    self.assertTrue(state[name].endswith('/releases/old'), state)
                if name == 'core':
                    self.assertRegex(calls, r'systemctl stop [^\n]*assisthub-core')
                    self.assertIn('failed-core', calls)
                    self.assertTrue(state['failed_core'])
                if name == 'attendance':
                    self.assertIn('moodle-rollback:', calls)
                    self.assertEqual(state['compose'], 'original compose')

    def test_probe_failure_never_switches_or_stops_core(self):
        r, calls, state = self.drive('core','core-probe')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('ROLLBACK', r.stdout+r.stderr)
        self.assertNotIn('current.new', calls)
        self.assertNotIn('systemctl stop', calls)
        self.assertTrue(state['core'].endswith('/old'))

    def test_school_preflight_failure_restores_config(self):
        r, calls, state = self.drive('school','school-preflight')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('original', state['school_config'])
        self.assertNotIn('systemctl restart', calls)

    def test_school_preflight_reduction_passes_with_nonzero_exits(self):
        baseline = ('MISSING binding.gateway_owner_chat\nFAIL runtime.school_ingress_native\n'
                    'MISSING plugins.mimi_capabilities_enabled\nMISSING plugins.mimi_capabilities_mount')
        after = ('MISSING binding.gateway_owner_chat\nPASS runtime.school_ingress_native\n'
                 'PASS plugins.mimi_capabilities_enabled\nPASS plugins.mimi_capabilities_mount')
        r, calls, state = self.drive('school', baseline=baseline, after=after)
        self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
        self.assertNotIn('ROLLBACK', r.stdout)
        self.assertTrue(state['plugin_present'])
        self.assertLess(r.stdout.index('BASELINE'), r.stdout.index('SWITCH'))
        self.assertLess(calls.index('preflight baseline'), calls.index('school-patch'))
        self.assertLess(calls.index('school-patch'), calls.index('preflight after'))
        self.assertLess(calls.index('preflight after'), calls.index('systemctl restart'))
        probes = [line for line in calls.splitlines() if line.startswith('python3 - school-preflight ')]
        self.assertEqual(len(probes), 2)
        self.assertEqual(probes[0], probes[1])
        self.assertNotIn('synthetic-private-diagnostic', r.stdout+r.stderr)

    def test_school_preflight_new_failure_rolls_back_without_restart(self):
        for status in ('MISSING', 'FAIL'):
            for installed in (False, True):
                with self.subTest(status=status, installed=installed):
                    r, calls, state = self.drive('school', installed_plugin=installed,
                        baseline='MISSING binding.gateway_owner_chat\nPASS mcp.launch',
                        after=f'MISSING binding.gateway_owner_chat\n{status} mcp.launch')
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn('ROLLBACK', r.stdout)
                    self.assertIn('mcp.launch', r.stdout)
                    self.assertIn('preflight baseline', calls)
                    self.assertIn('preflight after', calls)
                    self.assertIn('original', state['school_config'])
                    self.assertEqual(state['plugin_present'], installed)
                    self.assertEqual(state['plugin_source'], '# original plugin' if installed else None)
                    self.assertNotIn('systemctl restart', calls)
                    self.assertNotIn('systemctl stop', calls)

    def test_school_preflight_mimi_baseline_failures_must_clear(self):
        ids = ('plugins.mimi_capabilities_enabled', 'plugins.mimi_capabilities_mount')
        baseline = '\n'.join('MISSING '+key for key in ids)
        for remaining in (ids[:1], ids[1:], ids):
            with self.subTest(remaining=remaining):
                after = '\n'.join(('FAIL ' if key in remaining else 'PASS ')+key for key in ids)
                r, calls, state = self.drive('school', baseline=baseline, after=after)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('ROLLBACK', r.stdout)
                self.assertIn('preflight after', calls)
                self.assertIn('original', state['school_config'])
                self.assertFalse(state['plugin_present'])
                self.assertNotIn('systemctl restart', calls)

    def test_school_preflight_absent_optional_checks_are_reported(self):
        r, calls, _ = self.drive('school', baseline='MISSING mcp.launch', after='FAIL mcp.launch')
        self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
        for key in ('plugins.mimi_capabilities_enabled', 'plugins.mimi_capabilities_mount'):
            self.assertIn('SKIP '+key, r.stdout)
        self.assertIn('preflight after', calls)

    def test_school_preflight_invalid_evidence_fails_closed_and_redacts(self):
        for output, rc in (('', 0), ('private synthetic-profile value', 1),
                           ('PASS config.parse\nprivate synthetic-profile value', 1),
                           ('PASS config.parse\nMISSING config.parse', 1),
                           ('PASS config.parse', 9)):
            for phase in ('baseline', 'after'):
                with self.subTest(output=output, rc=rc, phase=phase):
                    kwargs = {phase: output, phase+'_rc': rc}
                    r, calls, state = self.drive('school', **kwargs)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertNotIn('synthetic-profile', r.stdout+r.stderr)
                    self.assertNotIn('synthetic-private-diagnostic', r.stdout+r.stderr)
                    self.assertNotIn('systemctl restart', calls)
                    self.assertIn('original', state['school_config'])
                    self.assertFalse(state['plugin_present'])
                    if phase == 'baseline': self.assertNotIn('SWITCH', r.stdout)
                    else: self.assertIn('ROLLBACK', r.stdout)

    def test_core_indented_active_dependents_restart_and_verify(self):
        reverse = ('assisthub-core.service\n  assisthub-school.service\n\tworker@one.service\n'
                   '  inactive.service\n  assisthub-api.service\n  assisthub-drain.service\n  ignored.target')
        r, calls, _ = self.drive('core', reverse=reverse)
        self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
        self.assertIn('systemctl is-active --quiet assisthub-school.service', calls)
        self.assertIn('systemctl is-active --quiet inactive.service', calls)
        for operation in ('stop', 'restart', 'is-active'):
            lines = [line for line in calls.splitlines()
                     if line.startswith('systemctl '+operation+' assisthub-api assisthub-drain') or
                     line.startswith('systemctl '+operation+' assisthub-core assisthub-api')]
            self.assertTrue(lines, operation)
            for line in lines:
                self.assertIn('assisthub-school.service', line)
                self.assertIn('worker@one.service', line)
                self.assertNotIn('inactive.service', line)
                self.assertNotIn('ignored.target', line)

    def test_core_inactive_dependent_verification_rolls_back(self):
        r, calls, state = self.drive('core', fail='dependent-inactive',
                                    reverse='  assisthub-school.service')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('ROLLBACK', r.stdout)
        self.assertTrue(state['core'].endswith('/old'))
        self.assertTrue(state['failed_core'])
        self.assertIn('systemctl restart assisthub-api assisthub-drain assisthub-school.service', calls)

    def test_attendance_transport_and_migration_fail_closed(self):
        for fail in ('transport', 'migrate'):
            with self.subTest(fail=fail):
                r, calls, state = self.drive('attendance',fail)
                self.assertNotEqual(r.returncode,0)
                self.assertNotIn('current.new',calls)
                self.assertTrue(state['attendance'].endswith('/old'))

    def test_invalid_revision_has_no_mutation(self):
        for name in NAMES:
            with self.subTest(name=name):
                r, calls, _ = self.drive(name, rev='../bad')
                self.assertNotEqual(r.returncode, 0)
                self.assertNotIn('current.new', calls)
                self.assertNotIn('systemctl restart', calls)
                self.assertNotIn('docker tag', calls)

    def test_backup_failure_has_no_switch(self):
        r, calls, state = self.drive('core', 'core-backup')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn('current.new', calls)
        self.assertNotIn('systemctl stop', calls)
        self.assertFalse(state['failed_core'])

    def test_existing_release_is_rejected_without_mutation(self):
        for name in NAMES:
            with self.subTest(name=name):
                r, calls, _ = self.drive(name, existing=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertNotIn('current.new', calls)
                self.assertNotIn('systemctl restart', calls)

    def test_real_disk_gate_rejects_insufficient_space(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, archive = Path(tmp)/'core.db', Path(tmp)/'src.tgz'
            db.write_bytes(b'synthetic')
            with tarfile.open(archive, 'w:gz') as tgz:
                member = tarfile.TarInfo('core/synthetic.txt'); member.size = 4
                tgz.addfile(member, io.BytesIO(b'fake'))
            argv = ['-', 'core-space', str(db), str(archive), tmp, tmp]
            with patch.object(sys, 'argv', argv), patch('shutil.disk_usage', return_value=types.SimpleNamespace(free=0)):
                with self.assertRaises(SystemExit): exec(block('core','core-space'), {})

    def test_real_mcp_gate_checks_schema_old_calls_and_new_tool_exclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp)/'core.db'
            with sqlite3.connect(db) as c:
                c.execute('create table schema_meta(key text, value text)')
                c.execute("insert into schema_meta values('schema_version','18')")
            class FakeClient:
                def __init__(self, *a, **kw): pass
                def call(self, *a): return {'schema_version':18}
            for mode in ('good', 'new-tool-leaked', 'old-call-unavailable'):
                with self.subTest(mode=mode):
                    protocol = types.ModuleType('assisthub_core.core_protocol'); protocol.CoreClient = FakeClient
                    mcp = types.ModuleType('assisthub_core.tools.mcp_server')
                    mcp.CoreDispatcher = lambda *a, **kw: object()
                    def handle(msg, dispatcher):
                        if msg['method'] == 'tools/list':
                            names = ['get_attendance', 'get_moodle_assignments']
                            if mode == 'new-tool-leaked': names.append('search_moodle')
                            return {'result':{'tools':[{'name':n} for n in names]}}
                        status = 'unavailable' if mode == 'old-call-unavailable' else 'unknown'
                        return {'result':{'isError':False, 'content':[{'text':json.dumps({'status':status})}]}}
                    mcp.handle_message = handle
                    with patch.dict(sys.modules, {'assisthub_core.core_protocol':protocol,
                                                  'assisthub_core.tools.mcp_server':mcp}), patch.object(
                            sys,'argv',['-', 'core-verify', '/synthetic/socket', str(db)]), patch('time.sleep'):
                        if mode == 'good': exec(block('core','core-verify'),{})
                        else:
                            with self.assertRaises(SystemExit): exec(block('core','core-verify'),{})

    def test_final_backup_failure_restarts_old_without_restore(self):
        r, calls, state = self.drive('core', 'core-freeze-backup')
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn('current.new', calls)
        self.assertIn('systemctl restart assisthub-core', calls)
        self.assertFalse(state['failed_core'])

    def test_verification_failure_restores_previous_release(self):
        for name, phase in (('core','core-verify'), ('school','plugin-error'),
                            ('attendance','attendance-verify')):
            with self.subTest(name=name):
                r, calls, state = self.drive(name, phase)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn('ROLLBACK', r.stdout+r.stderr)
                if name == 'school':
                    self.assertIn('original', state['school_config'])
                    self.assertFalse(state['plugin_present'])
                else:
                    self.assertTrue(state[name].endswith('/old'))

    def test_real_unit_resolution_uses_file_precedence_without_shell(self):
        for name, label, keys in (('core','core-settings', {'ASSISTHUB_DB_PATH':'/synthetic/db',
                                                       'ASSISTHUB_CORE_SOCKET':'/synthetic/socket'}),
                                 ('school','school-settings', {'HERMES_HOME':'/synthetic/school'})):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                env = Path(tmp)/'unit.env'
                env.write_text('\n'.join(k+'='+v for k,v in keys.items())+'\nUNRELATED=synthetic')
                def check_output(argv, **kwargs):
                    prop = argv[3]
                    if prop == '--property=Environment': return next(iter(keys))+'=/wrong'
                    if prop == '--property=EnvironmentFiles': return str(env)+' (ignore_errors=no)'
                    if prop == '--property=User': return 'assisthub-'+name
                    self.fail(str(argv))
                out = io.StringIO()
                with patch('subprocess.check_output', side_effect=check_output), contextlib.redirect_stdout(out):
                    exec(compile(block(name,label),'<settings>','exec'),{})
                self.assertEqual(out.getvalue().splitlines(), [*keys.values(), 'assisthub-'+name])

    def test_real_plugin_log_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp)/'log'
            for text, fails in (('loaded mimi_capabilities',False),
                                ('Failed to load plugin mimi_capabilities',True),
                                ('plugin mimi_capabilities: error loading',True)):
                with self.subTest(log=text):
                    log.write_text(text)
                    with patch.object(sys,'argv',['-','school-logs',str(log)]):
                        if fails:
                            with self.assertRaises(SystemExit): exec(block('school','school-logs'),{})
                        else: exec(block('school','school-logs'),{})

    def test_python_backup_integrity_and_probe_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, backup, probe = [Path(tmp)/n for n in ('live.sqlite','backup.sqlite','schema-probe.sqlite')]
            with sqlite3.connect(db) as c:
                c.execute('create table schema_meta(key text, value text)')
                c.execute("insert into schema_meta values('schema_version','16')")
            with patch.object(sys, 'argv', ['-', 'core-backup', str(db), str(backup)]):
                exec(compile(block('core','core-backup'), '<backup>', 'exec'), {})
            class FakeStore:
                def __init__(self, path, blobs):
                    self.path = path
                    with sqlite3.connect(path) as c:
                        c.execute("update schema_meta set value='18'")
                def close(self): pass
            fake = types.ModuleType('assisthub_core'); fake.store = types.SimpleNamespace(Store=FakeStore)
            with patch.dict(sys.modules, {'assisthub_core': fake}), patch.object(
                    sys, 'argv', ['-', 'core-probe', str(backup), str(probe), str(Path(tmp)/'blobs')]):
                exec(compile(block('core','core-probe'), '<probe>', 'exec'), {})
            for path, version in ((db,'16'),(backup,'16'),(probe,'18')):
                with sqlite3.connect(path) as c:
                    self.assertEqual(c.execute('select value from schema_meta').fetchone()[0], version)
                    self.assertEqual(c.execute('pragma integrity_check').fetchone()[0], 'ok')

    def test_school_patch_preserves_unrelated_data_and_is_idempotent(self):
        import yaml
        for serializer in (json.dumps, yaml.safe_dump):
            with self.subTest(format=serializer.__name__), tempfile.TemporaryDirectory() as tmp:
                config = Path(tmp)/'config.yaml'
                before = {'model':{'default':'synthetic'},'plugins':{'enabled':['old'], 'other':True},
                          'delegation':{'model':'keep','fallback_providers':['old']}, 'private':'synthetic'}
                config.write_text(serializer(before))
                for _ in range(2):
                    with patch.object(sys,'argv',['-', 'school-patch',str(config)]):
                        exec(compile(block('school','school-patch'),'<patch>','exec'),{})
                actual = yaml.safe_load(config.read_text())
                expected = json.loads(json.dumps(before))
                expected['plugins']['enabled'].append('mimi_capabilities')
                expected['delegation']['fallback_providers'] = []
                self.assertEqual(actual, expected)


if __name__ == '__main__':
    unittest.main()
