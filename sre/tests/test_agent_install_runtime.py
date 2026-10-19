"""Rooted installer and isolated installed-daemon regressions (no host services)."""
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]


class InstalledAgentTests(unittest.TestCase):
    def setUp(self):
        # Installed code stays in the assigned worktree, never in /tmp.
        self.temporary = tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix='.agent-install-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.lib = self.root / 'usr/local/lib/sre'
        self.unit = self.root / 'etc/systemd/system/sre-agent.service'

    def install(self, mode='--agent-only', success=True):
        result = subprocess.run(['sh', str(REPO / 'sre/install.sh'), mode,
                                 '--destdir', str(self.root)], cwd=REPO,
            env={'PATH': '/usr/bin:/bin'},
            text=True, capture_output=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def child(self, code, **extra):
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=self.root,
            env={'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(self.lib / 'agent'),
                 'PYTHONNOUSERSITE': '1', **extra}, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_installed_import_closure_and_both_backends(self):
        self.install()
        expected = {str(p.relative_to(REPO / 'sre/agent')) for p in (REPO / 'sre/agent').glob('*.py')}
        expected.update({'adapters/__init__.py', 'adapters/lark_status/__init__.py',
            'adapters/lark_status/lark.py', *('adapters/notify/' + name + '.py'
                for name in ('__init__', 'factory', 'outbox', 'lark'))})
        actual = {str(p.relative_to(self.lib / 'agent')) for p in (self.lib / 'agent').rglob('*') if p.is_file()}
        self.assertEqual(actual, expected, 'ship the SRE runtime import closure only')
        self.assertEqual({p.name for p in (self.lib / 'state').iterdir()},
                         {'collect.py', 'nodeprobe.py', 'redact.py'})
        self.child('''
import daemon
from adapters.notify.factory import get_notifier, is_wecom
assert callable(daemon.main)
import sys
assert 'assisthub_core' not in sys.modules
assert get_notifier(environ={}, client=object(), chat_id='test-chat').backend == 'lark'
assert is_wecom(get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND':'wecom',
                                     'ASSISTHUB_WECOM_OUTBOX':'outbox'}))
''')

    def test_wecom_main_does_not_read_feishu_environment_for_sensitive_approval(self):
        self.install()
        self.child('''
import json, os, re, sys
from pathlib import Path
from unittest.mock import patch
import daemon
import redact

# Backend selection does not read FEISHU_* environment variables. The real
# collect.load_guard reads profile .env secret values for redaction; this
# fixture replaces that host-file read with a synthetic guard only.
class NoFeishuEnvironment(dict):
    def __getitem__(self, key):
        assert not str(key).startswith('FEISHU_'), key
        return super().__getitem__(key)
    def get(self, key, default=None):
        assert not str(key).startswith('FEISHU_'), key
        return super().get(key, default)
    def __contains__(self, key):
        assert not str(key).startswith('FEISHU_'), key
        return super().__contains__(key)

guard = redact.SecretGuard()
guard.add_raw('TEST-SECRET-123456789')
seen = []
def serve(ops):
    ops.guard = lambda: guard
    result = ops.handle({'op':'request_action', 'args':{
        'action':'run_command', 'command':'echo TEST-SECRET-123456789'}})
    assert result['ok'], result
    messages = list(Path('outbox/new').glob('*.json'))
    assert len(messages) == 1
    envelope = json.loads(messages[0].read_text())
    assert envelope['to'] == 'owner' and envelope['source'] == 'sre-agent'
    assert envelope['sensitive'] is True and envelope['dedupe_key'] is None
    text = envelope['body']['content']
    assert 'TEST-SECRET-123456789' not in text, text
    assert '<secret>' in text, text
    code = re.search(r'审批码 (\\d{6})', text).group(1)
    assert code not in json.dumps(result) and 'code' not in result['result']
    assert len(ops.pending) == 1 and next(iter(ops.pending.values()))['code'] == code
    assert next(iter(ops.pending.values()))['params']['command'] == 'echo TEST-SECRET-123456789'
    seen.append(ops)
with patch.object(os, 'environ', NoFeishuEnvironment(ASSISTHUB_NOTIFY_BACKEND='wecom',
                                        ASSISTHUB_WECOM_OUTBOX='outbox')), \\
     patch.object(daemon, 'serve', side_effect=serve), \\
     patch.object(daemon.threading, 'Thread'), \\
     patch('socket.socket', side_effect=AssertionError('network forbidden')):
    daemon.main()
assert len(seen) == 1
assert 'adapters.notify.lark' not in sys.modules
assert 'adapters.lark_status.lark' not in sys.modules
''')

    def test_minimal_overlay_sources_suffice_and_failed_staging_preserves_install(self):
        package = self.root / 'package'
        sources = ['sre/install.sh', 'sre/systemd/sre-agent.service', 'adapters/__init__.py']
        sources += [str(p.relative_to(REPO)) for p in (REPO / 'sre/agent').glob('*.py')]
        sources += ['sre/state/' + name + '.py' for name in ('collect', 'nodeprobe', 'redact')]
        sources += ['adapters/notify/' + name + '.py' for name in ('__init__', 'factory', 'outbox', 'lark')]
        sources += ['adapters/lark_status/' + name + '.py' for name in ('__init__', 'lark')]
        for source in sources:
            destination = package / source
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / source, destination)
        def install_package():
            return subprocess.run(['sh', str(package / 'sre/install.sh'), '--agent-only',
                                   '--destdir', str(self.root)],
                env={'PATH':'/usr/bin:/bin'}, text=True, capture_output=True)
        installed = install_package()
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        self.child("import daemon; from adapters.notify.factory import get_notifier")
        before = (self.lib / 'agent/daemon.py').read_bytes()
        (package / 'adapters/notify/outbox.py').unlink()
        failed = install_package()
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual((self.lib / 'agent/daemon.py').read_bytes(), before)
        self.assertFalse((self.lib / 'previous').exists())
        self.assertFalse((self.lib / '.install-lock').exists())

    def test_install_is_idempotent_and_previous_payload_can_be_restored(self):
        self.install()
        # Represent a real older installed generation and a local unit override.
        old_daemon = b'# previous generation\n'
        (self.lib / 'agent/daemon.py').write_bytes(old_daemon)
        (self.lib / 'agent/legacy.py').write_text('# old only\n')
        (self.lib / 'state/collect.py').write_text('# previous collector\n')
        old_unit = self.unit.read_bytes() + b'\n# previous unit\n'
        self.unit.write_bytes(old_unit)
        self.install()
        self.assertFalse((self.lib / 'agent/legacy.py').exists())
        backup = (self.lib / 'previous').resolve()
        self.assertEqual((backup / 'agent/daemon.py').read_bytes(), old_daemon)
        self.assertEqual((backup / 'sre-agent.service').read_bytes(), old_unit)
        self.install()
        self.assertEqual((self.lib / 'previous').resolve(), backup, 'no-op must preserve rollback')
        self.install('--rollback-agent')
        self.assertEqual((self.lib / 'agent/daemon.py').read_bytes(), old_daemon)
        self.assertTrue((self.lib / 'agent/legacy.py').exists())
        self.assertEqual((self.lib / 'state/collect.py').read_text(), '# previous collector\n')
        self.assertEqual(self.unit.read_bytes(), old_unit)
        self.assertTrue(backup.exists(), 'rollback never discards its input snapshot')

    def test_rollback_without_snapshot_fails_without_installing(self):
        result = self.install('--rollback-agent', success=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no previous SRE installation', result.stdout + result.stderr)
        self.assertFalse((self.lib / 'agent').exists())

    def test_agent_overlay_and_rollback_preserve_publisher_and_other_state_files(self):
        state = self.lib / 'state'
        state.mkdir(parents=True)
        publisher = state / 'publish.py'
        publisher.write_bytes(b'# installed publisher: must stay untouched\n')
        publisher.chmod(0o640)
        publisher_before = publisher.stat()
        (state / 'local.json').write_bytes(b'{"local": true}\n')
        (state / 'collect.py').write_bytes(b'# previous collector\n')
        self.install()
        self.assertEqual({p.name for p in state.iterdir()},
                         {'collect.py', 'nodeprobe.py', 'redact.py', 'publish.py', 'local.json'})
        self.assertEqual({p.name for p in (self.lib / 'previous/state').iterdir()}, {'collect.py'})
        # An independent publisher update after the overlay must survive rollback.
        self.assertEqual(publisher.read_bytes(), b'# installed publisher: must stay untouched\n')
        self.assertEqual(publisher.stat().st_mtime_ns, publisher_before.st_mtime_ns)
        self.assertEqual(publisher.stat().st_mode, publisher_before.st_mode)
        publisher.write_bytes(b'# independently updated publisher\n')
        backup = (self.lib / 'previous').resolve()
        self.install()
        self.assertEqual((self.lib / 'previous').resolve(), backup,
                         'unrelated publisher changes must not advance rollback')
        self.install('--rollback-agent')
        self.assertEqual(publisher.read_bytes(), b'# independently updated publisher\n')
        self.assertEqual((state / 'local.json').read_bytes(), b'{"local": true}\n')
        self.assertEqual((state / 'collect.py').read_bytes(), b'# previous collector\n')
        self.assertFalse((state / 'nodeprobe.py').exists())
        self.assertFalse((state / 'redact.py').exists())

    def test_inherited_destdir_is_rejected_before_writing(self):
        for value in (str(self.root), ''):
            with self.subTest(value=value):
                result = subprocess.run(['sh', str(REPO / 'sre/install.sh'), '--agent-only'],
                    env={'PATH': '/usr/bin:/bin', 'DESTDIR': value},
                    text=True, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('DESTDIR', result.stderr)
                self.assertIn('--destdir', result.stderr)
                self.assertFalse(self.lib.exists())

    def test_explicit_destdir_overrides_inherited_value(self):
        result = subprocess.run(['sh', str(REPO / 'sre/install.sh'), '--agent-only',
                                 '--destdir', str(self.root)],
            env={'PATH': '/usr/bin:/bin', 'DESTDIR': str(self.root / 'ignored')},
            text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.lib / 'agent/daemon.py').is_file())
        self.assertFalse((self.root / 'ignored').exists())

    def test_missing_notify_backend_warns_about_lark_fallback_and_disabled_approvals(self):
        notify_env = self.root / 'etc/sre-agent/notify.env'
        notify_env.parent.mkdir(parents=True)
        for contents in (None, '# ASSISTHUB_NOTIFY_BACKEND=wecom\n',
                         'ASSISTHUB_WECOM_OUTBOX=/some/spool\n'):
            with self.subTest(contents=contents):
                if contents is not None:
                    notify_env.write_text(contents)
                result = self.install()
                self.assertIn('WARNING', result.stderr)
                self.assertIn('lark', result.stderr)
                self.assertIn('approvals', result.stderr)
        notify_env.write_text('ASSISTHUB_NOTIFY_BACKEND=wecom\n')
        self.assertNotIn('WARNING', self.install().stderr)

    def test_service_has_explicit_privileged_identity_and_optional_notify_environment(self):
        unit = (REPO / 'sre/systemd/sre-agent.service').read_text()
        for line in ('User=root', 'Group=root', 'UMask=0007',
                     'EnvironmentFile=-/etc/sre-agent/notify.env'):
            self.assertIn(line, unit.splitlines())
        self.assertFalse(any(line.startswith('Environment=FEISHU_') for line in unit.splitlines()))
