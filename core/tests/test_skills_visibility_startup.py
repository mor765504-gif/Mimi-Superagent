"""Core startup with a real Store/release service and synthetic discovery/IPC."""
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from adapters.secretary_school import core_runtime, discovery
from assisthub_core.skills_release import runtime
from assisthub_core.store import Store
from assisthub_core.tools.source_health import build_source_health


class VisibilityStartupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='/tmp')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / 'release').mkdir()
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.addCleanup(self.store.close)
        self.discovery = Mock(spec=discovery.FilesystemDiscovery)
        self.discovery.reload_view.return_value = {'version': 1, 'content_hash': 'synthetic-hash'}
        self.release = runtime.release_factory(owner='owner', root=self.root / 'release',
            profiles=['default'], school_uid=os.geteuid() + 10000, discovery=self.discovery,
            tools=[], scenarios=Mock(), confirmations=Mock())(self.store)
        self.release.publisher.restore_visibility = Mock()
        self.release.publisher.quarantine = Mock()
        self.add_head('meeting-brief')
        self.core = SimpleNamespace(store=self.store, services=SimpleNamespace(release=self.release))
        self.config = {'source_root': str(Path(core_runtime.__file__).resolve().parents[2]),
            'school_user': 'synthetic-school', 'core_turn_key_file': 'synthetic-key',
            'owner': 'owner', 'chat': 'chat', 'usage_spool': str(self.root / 'usage'),
            'broker_socket': str(self.root / 'broker'),
            'release': {'root': str(self.root / 'release'), 'targets': {'default': str(self.root / 'target')},
                'hermes_python': 'synthetic-python', 'hermes_source': 'synthetic-source',
                'tools': [], 'scenario_command': ['/synthetic-probe']},
            'core': {'db': 'synthetic-db', 'blobs': 'synthetic-blobs',
                'socket': 'synthetic-worker', 'host_socket': 'synthetic-host'}}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(core_runtime.pwd, 'getpwnam',
            return_value=SimpleNamespace(pw_uid=os.geteuid() + 10000)))
        self.stack.enter_context(patch.object(core_runtime, 'load_key', return_value=b'a' * 32))
        self.stack.enter_context(patch.object(core_runtime, 'TrustedScenarioCommand'))
        self.stack.enter_context(patch('assisthub_core.server.CoreServer', return_value=self.core))
        self.stack.enter_context(patch.object(core_runtime, 'BrokerServer'))
        self.cleanup = self.stack.enter_context(patch.object(core_runtime, 'close_unstarted_core'))

    def add_head(self, skill):
        draft = {'sources': {}, 'version': 1, 'content_hash': 'synthetic-hash'}
        self.store.conn.execute('INSERT INTO secretary_skill_candidates VALUES (?,?,?,?,?)',
            (skill, 1, 'synthetic-hash', json.dumps(draft), 'tested'))
        self.store.conn.execute('INSERT INTO secretary_skill_heads VALUES (?,?,?,?,?)',
            ('default', skill, None, 1, 'synthetic-hash'))

    def build(self):
        return core_runtime.build_runtime(self.config, provider_env={})

    def health(self, skill='meeting-brief'):
        rows = [dict(row) for row in self.store.conn.execute('SELECT * FROM component_health')]
        rows = [row for row in rows if json.loads(row['summary'])['skill_id'] == skill]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def environment_error(self):
        return getattr(discovery, 'NativeDiscoveryEnvironmentError', RuntimeError)('target_config_unreadable')

    def test_environment_failure_builds_without_visibility_mutation_and_is_readable(self):
        self.discovery.reload_view.side_effect = self.environment_error()
        self.assertIs(self.build()[0], self.core)
        self.release.publisher.restore_visibility.assert_not_called()
        self.release.publisher.quarantine.assert_not_called()
        row = self.health()
        self.assertEqual(row['health'], 'degraded')
        self.assertEqual(row['reason_code'], 'target_config_unreadable')
        self.assertEqual(json.loads(row['summary']), {'profile': 'default', 'skill_id': 'meeting-brief',
            'reason': 'target_config_unreadable'})
        response = build_source_health(lambda: [row])
        self.assertEqual(response['data']['sources']['hermes']['color'], 'yellow')
        self.cleanup.assert_not_called()

    def test_deterministic_mismatch_quarantines(self):
        self.discovery.reload_view.side_effect = ValueError('native_skill_readback_mismatch')
        self.assertIs(self.build()[0], self.core)
        self.release.publisher.quarantine.assert_called_once_with('default', 'meeting-brief')
        self.release.publisher.restore_visibility.assert_not_called()

    def test_observed_manifest_mismatch_quarantines(self):
        self.discovery.reload_view.return_value = {'version': 2, 'content_hash': 'different-hash'}
        self.build()
        self.release.publisher.quarantine.assert_called_once_with('default', 'meeting-brief')
        self.release.publisher.restore_visibility.assert_not_called()

    def test_restore_deterministic_mismatch_quarantines(self):
        for code in ('native_skill_readback_mismatch', 'approved_head_mismatch'):
            with self.subTest(code=code):
                self.release.publisher.quarantine.reset_mock()
                self.release.publisher.restore_visibility.side_effect = ValueError(code)
                self.assertIs(self.build()[0], self.core)
                self.release.publisher.quarantine.assert_called_once_with('default', 'meeting-brief')

    def test_quarantine_failure_degrades_and_next_head_continues(self):
        self.add_head('second-skill')
        self.discovery.reload_view.side_effect = [ValueError('native_skill_readback_mismatch'),
            {'version': 1, 'content_hash': 'synthetic-hash'}]
        self.release.publisher.quarantine.side_effect = RuntimeError('quarantine readback unconfirmed')
        self.assertIs(self.build()[0], self.core)
        self.assertEqual(self.health()['health'], 'degraded')
        self.assertEqual(self.health()['reason_code'], 'quarantine_readback_unconfirmed')
        self.release.publisher.restore_visibility.assert_called_once_with('default', 'second-skill',
            {'version': 1, 'content_hash': 'synthetic-hash'})

    def test_environment_failure_does_not_block_next_head(self):
        self.add_head('second-skill')
        self.discovery.reload_view.side_effect = [self.environment_error(),
            {'version': 1, 'content_hash': 'synthetic-hash'}]
        self.assertIs(self.build()[0], self.core)
        self.release.publisher.restore_visibility.assert_called_once_with('default', 'second-skill',
            {'version': 1, 'content_hash': 'synthetic-hash'})

    def test_restore_failure_degrades_without_followup_mutation(self):
        self.release.publisher.restore_visibility.side_effect = self.environment_error()
        self.assertIs(self.build()[0], self.core)
        self.assertEqual(self.health()['health'], 'degraded')
        self.release.publisher.quarantine.assert_not_called()

    def test_recovery_clears_previous_degraded_health(self):
        self.discovery.reload_view.side_effect = self.environment_error()
        self.build()
        self.discovery.reload_view.side_effect = None
        self.build()
        self.assertEqual(self.health()['health'], 'healthy')

    def revoked_enrollment(self):
        from assisthub_core.learning.service import LearningService
        learning = LearningService(self.store, 'owner')
        learning.register_artifact('synthetic', 'v1', 'Synthetic', '',
            [{'unit_ref': '1', 'locator': {}, 'text': 'Synthetic fixture'}])
        key = learning.trusted_enrollment(sender='owner', profile='secretary-school',
            event_id='synthetic', text='把这本书给你学', artifact_ref='synthetic')
        eid = learning.call('enroll', {'request_key': key})['enrollment_id']
        self.store.conn.execute("UPDATE school_enrollments SET state='revoked' WHERE id=?", (eid,))
        return eid

    def test_revoke_failure_still_fails_startup_before_discovery(self):
        self.revoked_enrollment()
        self.store._school_release_revoke = Mock(side_effect=self.environment_error())
        with self.assertRaisesRegex(Exception, 'target_config_unreadable'):
            self.build()
        self.discovery.reload_view.assert_not_called()
        self.cleanup.assert_called_once_with(self.core)

    def test_revoke_runs_before_environment_degradation(self):
        eid = self.revoked_enrollment()
        events = []
        self.store._school_release_revoke = Mock(side_effect=lambda *args: events.append('revoke'))
        def probe(*args):
            events.append('probe')
            raise self.environment_error()
        self.discovery.reload_view.side_effect = probe
        self.build()
        self.assertEqual(events, ['revoke', 'probe'])
        self.assertEqual(self.store._school_release_revoke.call_args.args[0], eid)

    def test_source_mismatch_still_fails_startup(self):
        self.config['source_root'] = str(self.root / 'different-source')
        with self.assertRaisesRegex(ValueError, 'selected_release_source_mismatch'):
            self.build()

    def test_main_reports_class_and_stable_code_without_private_message(self):
        path = self.root / 'runtime.json'
        self.config['provider_env_file'] = str(self.root / 'provider.env')
        path.write_text(json.dumps(self.config)); path.chmod(0o600)
        provider = Path(self.config['provider_env_file'])
        provider.write_text('synthetic'); provider.chmod(0o600)
        for error, code in [(ValueError('selected_release_source_mismatch'), 'selected_release_source_mismatch'),
                            (self.environment_error(), 'target_config_unreadable'),
                            (RuntimeError('synthetic-private-secret'), 'runtime_setup_unavailable')]:
            with self.subTest(code=code), patch.object(core_runtime, '_env', return_value=({}, True)), \
                    patch.object(core_runtime, 'build_runtime', side_effect=error), \
                    patch('sys.stderr', new_callable=io.StringIO) as stderr:
                self.assertEqual(core_runtime.main(['--config', str(path)]), 78)
                self.assertIn(type(error).__name__, stderr.getvalue())
                self.assertIn(code, stderr.getvalue())
                self.assertNotIn('synthetic-private-secret', stderr.getvalue())

    def test_main_private_configuration_errors_remain_fatal(self):
        path = self.root / 'runtime.json'
        provider = self.root / 'provider.env'
        self.config['provider_env_file'] = str(provider)
        path.write_text(json.dumps(self.config))
        provider.write_text('synthetic')
        for config_mode, provider_mode, code in [
                (0o644, 0o600, 'private_core_runtime_config_required'),
                (0o600, 0o644, 'private_provider_env_required')]:
            path.chmod(config_mode); provider.chmod(provider_mode)
            with self.subTest(code=code), patch.object(core_runtime, 'build_runtime') as build, \
                    patch('sys.stderr', new_callable=io.StringIO) as stderr:
                self.assertEqual(core_runtime.main(['--config', str(path)]), 78)
                self.assertIn(code, stderr.getvalue())
                build.assert_not_called()

    def test_main_invalid_provider_remains_fatal(self):
        path = self.root / 'runtime.json'
        provider = self.root / 'provider.env'
        self.config['provider_env_file'] = str(provider)
        path.write_text(json.dumps(self.config)); path.chmod(0o600)
        provider.write_text('export SYNTHETIC_PROVIDER=1'); provider.chmod(0o600)
        with patch.object(core_runtime, 'build_runtime') as build, \
                patch('sys.stderr', new_callable=io.StringIO) as stderr:
            self.assertEqual(core_runtime.main(['--config', str(path)]), 78)
            self.assertIn('provider_env_invalid', stderr.getvalue())
            build.assert_not_called()
