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
    'list-dependencies --reverse --plain --no-legend assisthub-core') echo 'assisthub-school.service';;
    'is-active --quiet assisthub-school') return 0;;
  esac
  if [[ "$*" == restart* && "${FAIL_AT:-}" == restart && ! -e "$ONCE" ]]; then touch "$ONCE"; return 9; fi
}
python3() {
  local code; code=$(cat)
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
    school-logs) [[ "${FAIL_AT:-}" != plugin-error ]];;
    attendance-transport) [[ "${FAIL_AT:-}" != transport ]];;
  esac
}
runuser() {
  echo "runuser $*" >> "$CALLS"; shift 3
  if [[ "$1" == env ]]; then shift; while [[ "$1" == *=* ]]; do export "$1"; shift; done; fi
  "$@"
}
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
chmod() { echo "chmod $*" >> "$CALLS"; }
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
    def drive(self, name, fail='', rev='abcdef123456', existing=False):
        with tempfile.TemporaryDirectory(prefix='mimi-offline-') as tmp:
            p = Path(tmp)
            for d in ('opt/assisthub-lean/releases/old', 'opt/assisthub/attendance/releases/old',
                      'opt/assisthub/moodle/gateway', 'var/lib/school/plugins/existing',
                      'var/lib', 'root/runcaihub-backups', 'payload/attendance/moodle/gateway',
                      'payload/attendance/extractor/attendance',
                      'payload/deploy/hermes/plugins/mimi_capabilities', 'payload/core',
                      'payload/adapters', 'payload/ops', 'payload/sre'):
                (p/d).mkdir(parents=True, exist_ok=True)
            for base in ('opt/assisthub-lean', 'opt/assisthub/attendance'):
                (p/base/'current').symlink_to(p/base/'releases/old')
            (p/'var/lib/core.sqlite').write_text('synthetic database')
            (p/'var/lib/school/config.yaml').write_text('{"preserve":"original"}')
            (p/'var/lib/school/plugins/existing/plugin.yaml').write_text('original')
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
            (p/'archive.tgz').touch()
            if existing:
                base = 'opt/assisthub-lean' if name == 'core' else 'opt/assisthub/attendance'
                (p/base/'releases'/f'{rev}-mimi-expansion').mkdir()
            text = source(name)
            for prefix in ('/opt/', '/var/lib/', '/root/', '/run/', '/etc/', '/home/'):
                text = text.replace(prefix, str(p)+prefix)
            env = dict(os.environ, FIX=str(p), CALLS=str(p/'calls'), ONCE=str(p/'once'),
                       PAYLOAD=str(p/'payload'), SRC_REV=rev, SRC_TGZ=str(p/'archive.tgz'),
                       FAIL_AT=fail, PYTHONDONTWRITEBYTECODE='1', REAL_PYTHON=sys.executable)
            result = subprocess.run(['bash', '-s'], input=FAKES+'\n'+text, env=env,
                                    text=True, capture_output=True, timeout=15)
            calls = (p/'calls').read_text() if (p/'calls').exists() else ''
            state = {'core': str((p/'opt/assisthub-lean/current').resolve()),
                     'attendance': str((p/'opt/assisthub/attendance/current').resolve()),
                     'school_config': (p/'var/lib/school/config.yaml').read_text(),
                     'compose': (p/'opt/assisthub/moodle/compose.yaml').read_text(),
                     'failed_core': bool(list(p.glob('root/runcaihub-backups/*/failed-core/core.sqlite'))),
                     'plugin_present': (p/'var/lib/school/plugins/mimi_capabilities').exists()}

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
        for name in ('core', 'attendance'):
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
