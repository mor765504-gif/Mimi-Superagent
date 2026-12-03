"""Focused backend authorization regressions; no device/UI acceptance claims."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

_REPO = Path(__file__).resolve().parents[3]
_FRONTEND = (_REPO.parent / 'frontend') if (_REPO.name == 'backend' and not (_REPO / 'frontend').is_dir() and (_REPO.parent / 'frontend').is_dir()) else (_REPO / 'frontend')
if str(_FRONTEND) not in sys.path:
    sys.path.insert(0, str(_FRONTEND))

from server.app import App, Request, RemoteAccessConfig
from server.shared.transport import ApiError
from server.features.desktop_target.feature import DesktopTargets, register, BASE
from deploy.mimi_cli.native_gui_runtime import current_turn_gui_context, bind_turn_gui_context


class DesktopTargetTests(unittest.TestCase):
    def setUp(self):
        self.auth = dict(authenticated=True, principal='owner', profile='default', allowed_sessions=['s'])
        self.env = dict(environment_id='env:host:mac', node_id='node:local', session_id='s',
            lease_id='lease:1', kind='host', provider='macos-host', os='darwin', arch='arm64',
            capabilities=['gui'], lifecycle_state='ready', workspace_root='/tmp', handoff_dir='/tmp')
        self.policy = dict(remote_desktop=True, gui=True)
        self.route = dict(native_sid='s', state='active', available=True, revision=1)
        self.app = App(root=Path('.'), services={}, remote_config=RemoteAccessConfig(enabled=True))
        self.app.set_auth_provider(lambda request: deepcopy(self.auth))
        self.runtime = Mock()
        self.runtime.doctor.return_value = dict(ready=True)
        self.runtime.execute.return_value = dict(ok=True)
        self.app.services.update({'ui26.identity_for': lambda selector: deepcopy(self.auth),
            'remote_identity_for': lambda principal, profile: deepcopy(self.auth),
            'target_role': {'authorize_session': lambda auth, sid: sid in self.auth['allowed_sessions']},
            'mimi_profiles': SimpleNamespace(call=lambda *args: deepcopy(self.route)),
            'mimi_environment': lambda sid: deepcopy(self.env)})
        self.service = DesktopTargets(self.app, self.runtime, policy=lambda *args: deepcopy(self.policy))
        self.app.services['desktop_target'] = self.service
        register(self.app)
        self.binding = SimpleNamespace(scope=('owner', 'default'), operation_id='run-1',
            validate=lambda: dict(effective_native_sid='s'))
        self.turn = SimpleNamespace(session_id='s')
        self.agent = SimpleNamespace(session_id='s')

    def call(self, method, path, body=None, headers=None, query=None):
        req = Request(method, BASE + path, query or {}, headers or {}, body, auth=deepcopy(self.auth))
        handler = next(row[3] for row in self.app.routes if row[:2] == (method, BASE + path))
        return handler(req)

    def select(self, headers=None, target='env:host:mac'):
        return self.call('POST', '/select', dict(session_id='s', target_id=target), headers)

    @contextmanager
    def bound(self):
        with self.service.turn(self.binding, self.turn, self.agent):
            yield current_turn_gui_context()

    def test_explicit_routes_no_implicit_selection_and_clear(self):
        result = self.call('GET', '/targets', query={'session_id': ['s']})
        self.assertEqual(result, dict(targets=[dict(id='env:host:mac', name='Attached Mac')], selected_id=None))
        self.assertEqual(self.select()['selected_id'], 'env:host:mac')
        self.assertIsNone(self.select(target=None)['selected_id'])
        with self.bound() as turn:
            self.assertIsNone(turn)
        self.runtime.execute.assert_not_called()

    def test_other_owner_and_session_isolation(self):
        self.select()
        other = dict(self.auth, principal='other')
        with self.assertRaises(ApiError): self.service.targets(other, 's')
        with self.assertRaises(ApiError): self.service.targets(self.auth, 'other-session')
        self.auth['principal'] = 'other'
        self.assertIsNone(self.service.targets(self.auth, 's')['selected_id'])

    def test_no_fallback_without_current_host_environment_or_driver(self):
        for change in ('missing', 'vm', 'driver', 'policy'):
            with self.subTest(change=change):
                saved_env, saved_policy = deepcopy(self.env), deepcopy(self.policy)
                if change == 'missing': self.env = None
                if change == 'vm': self.env.update(kind='vm', provider='lima')
                if change == 'driver': self.runtime.doctor.return_value = dict(ready=False)
                if change == 'policy': self.policy['remote_desktop'] = False
                self.assertEqual(self.service.targets(self.auth, 's'), dict(targets=[], selected_id=None))
                with self.assertRaises(ApiError): self.select()
                self.env, self.policy = saved_env, saved_policy
                self.runtime.doctor.return_value = dict(ready=True)
        self.runtime.execute.assert_not_called()

    def test_screenshot_also_denied_without_general_gui_scope(self):
        self.policy['gui'] = False
        self.assertEqual(self.service.targets(self.auth, 's')['targets'], [])
        with self.bound() as turn: self.assertIsNone(turn)

    def test_native_turn_binding_runs_and_rejects_model_target(self):
        self.select()
        with self.bound() as turn:
            self.assertEqual(turn.run_id, 'run-1')
            self.assertTrue(turn.runtime.execute('capture', {}, environment=turn.environment, session_id='s')['ok'])
            for key in ('target_id', 'environment_id', 'session_id', 'driver_cmd'):
                self.assertFalse(turn.runtime.execute('capture', {key: 'spoof'})['ok'])
        self.assertIsNone(current_turn_gui_context())
        self.assertEqual(self.runtime.execute.call_count, 1)

    def test_revoked_and_replaced_selection_invalidates_existing_run(self):
        for change in ('clear', 'reselect', 'lease', 'route', 'policy', 'owner', 'native-run', 'service'):
            with self.subTest(change=change):
                self.setUp()
                self.select()
                with self.bound() as turn:
                    if change == 'clear': self.select(target=None)
                    if change == 'reselect': self.select(target=None); self.select()
                    if change == 'lease': self.env['lease_id'] = 'lease:2'
                    if change == 'route': self.route['revision'] = 2
                    if change == 'policy': self.policy['gui'] = False
                    if change == 'owner': self.auth['allowed_sessions'] = []
                    if change == 'native-run': self.binding.validate = lambda: dict(effective_native_sid='new')
                    if change == 'service': self.app.services.pop('desktop_target')
                    self.assertFalse(turn.runtime.execute('capture', {})['ok'])
                self.runtime.execute.assert_not_called()

    def test_remote_login_alone_no_host_scope_and_revocation_during_run(self):
        token, _ = self.app.remote_sessions.issue(principal='owner', profile='default', allowed_sessions=['s'], device_id='phone')
        headers = {'Authorization': 'Bearer ' + token}
        # Use the application's actual token extraction convention.
        if self.app._extract_remote_token(headers) != token:
            headers = {'Cookie': 'ui26_remote_session=' + token}
        self.policy['remote_desktop'] = False
        with self.assertRaises(ApiError): self.select(headers)
        self.policy['remote_desktop'] = True
        self.select(headers)
        with self.bound() as turn:
            self.app.remote_sessions.revoke(principal='owner', device_id='phone')
            self.assertFalse(turn.runtime.execute('capture', {})['ok'])
        self.runtime.execute.assert_not_called()

    def test_remote_new_session_uses_current_owner_scope_at_execution(self):
        token, _ = self.app.remote_sessions.issue(principal='owner', profile='default',
            allowed_sessions=['s', 'retired'], device_id='phone', follow_owner=True)
        self.auth['allowed_sessions'] = ['s', 'retired', 'new']
        self.env['session_id'] = self.route['native_sid'] = 'new'
        self.turn.session_id = self.agent.session_id = 'new'
        self.binding.validate = lambda: dict(effective_native_sid='new')
        request = Request('POST', BASE + '/select', {}, {'Authorization': 'Bearer ' + token},
            dict(session_id='new', target_id='env:host:mac'))
        status, result = self.app.handle(request)
        self.assertEqual(status, 200)
        self.assertEqual(result['selected_id'], 'env:host:mac')
        with self.bound() as turn:
            # Narrowing an unrelated session must not revoke this selection.
            self.auth['allowed_sessions'].remove('retired')
            self.assertTrue(turn.runtime.execute('capture', {})['ok'])
            self.auth['allowed_sessions'].remove('new')
            self.assertFalse(turn.runtime.execute('capture', {})['ok'])
        self.assertEqual(self.runtime.execute.call_count, 1)

    def test_fixed_scope_login_does_not_follow_owner_to_new_session(self):
        token, _ = self.app.remote_sessions.issue(principal='owner', profile='default',
            allowed_sessions=['s'], device_id='phone', follow_owner=False)
        self.auth['allowed_sessions'].append('new')
        self.env['session_id'] = self.route['native_sid'] = 'new'
        request = Request('POST', BASE + '/select', {}, {'Authorization': 'Bearer ' + token},
            dict(session_id='new', target_id='env:host:mac'))
        with self.assertRaises(ApiError):
            self.app.handle(request)
        self.assertEqual(self.service.selections, {})
        self.runtime.execute.assert_not_called()

    def test_select_checks_driver_readiness_once(self):
        self.select()
        self.runtime.doctor.assert_called_once()

    def test_remote_revocation_while_readiness_blocks_rejects_selection(self):
        token, _ = self.app.remote_sessions.issue(principal='owner', profile='default',
            allowed_sessions=['s'], device_id='phone')
        def readiness(**kwargs):
            self.app.remote_sessions.revoke(principal='owner', device_id='phone')
            return dict(ready=True)
        self.runtime.doctor.side_effect = readiness
        with self.assertRaises(ApiError) as error:
            self.select({'Authorization': 'Bearer ' + token})
        self.assertEqual(error.exception.code, 'DESKTOP_LOGIN_REVOKED')
        self.assertEqual(self.service.selections, {})
        self.runtime.doctor.assert_called_once()

    def test_parallel_clear_and_action_are_serialized(self):
        self.select()
        with self.bound() as turn:
            # Capture the proxy; ContextVars need not propagate across threads.
            proxy = turn.runtime
            with ThreadPoolExecutor(max_workers=2) as pool:
                pool.submit(self.select, None, None).result()
                result = pool.submit(proxy.execute, 'capture', {}).result()
            self.assertFalse(result['ok'])
        self.runtime.execute.assert_not_called()

    def test_nested_unselected_masks_outer_gui_binding(self):
        with bind_turn_gui_context(self.env, session_id='outer'):
            with self.bound() as turn: self.assertIsNone(turn)
            self.assertEqual(current_turn_gui_context().session_id, 'outer')

    def test_observed_revocation_needs_explicit_reselection_after_regrant(self):
        self.select()
        with self.bound() as turn:
            self.auth['allowed_sessions'] = []
            self.assertFalse(turn.runtime.execute('capture', {})['ok'])
            self.auth['allowed_sessions'] = ['s']
            self.assertFalse(turn.runtime.execute('capture', {})['ok'])
        self.assertIsNone(self.service.targets(self.auth, 's')['selected_id'])
        self.runtime.execute.assert_not_called()

    def test_routes_use_actual_app_auth_dispatch(self):
        request = Request('POST', BASE + '/select', {}, {}, dict(session_id='s', target_id='env:host:mac'))
        status, result = self.app.handle(request)
        self.assertEqual(status, 200)
        self.assertEqual(result['selected_id'], 'env:host:mac')
        token, _ = self.app.remote_sessions.issue(principal='other', profile='default', allowed_sessions=['s'])
        request = Request('GET', BASE + '/targets', {'session_id': ['s']}, {'Authorization': 'Bearer ' + token})
        with self.assertRaises(ApiError): self.app.handle(request)

    def test_expired_or_incomplete_environment_has_no_target(self):
        for field, value in (('lease_expires_at', 1), ('lease_expires_at', float('nan')),
                             ('session_id', ''), ('lease_id', ''), ('node_id', '')):
            with self.subTest(field=field, value=value):
                original = deepcopy(self.env)
                self.env[field] = value
                self.assertEqual(self.service.targets(self.auth, 's')['targets'], [])
                self.env = original

    def test_proxy_expires_with_native_turn(self):
        self.select()
        with self.bound() as turn:
            proxy = turn.runtime
        self.assertFalse(proxy.execute('capture', {})['ok'])
        self.runtime.execute.assert_not_called()

    def test_strict_selection_body(self):
        for body in ({'session_id': 's'}, {'session_id': 's', 'target_id': None, 'command': 'id'}):
            with self.assertRaises(ApiError): self.call('POST', '/select', body)

    def test_cloud_routes_dispatch_params_without_type_error(self):
        """Regression: App.handle() passes URL captures via request.params, never positional args."""
        from types import SimpleNamespace
        fake_store = SimpleNamespace(
            get_environment=lambda eid: {
                'env_id': eid,
                'kind': 'cloud_pc',
                'ssh_config': {'host': '192.168.64.2', 'port': 22, 'username': 'mimi'},
                'install_job_id': 'job-1',
            },
            _build_spec=lambda cfg: cfg,
            cloud=SimpleNamespace(
                probe_runtime=lambda _spec, _jid: {'service_running': True, 'display_present': True}
            ),
        )
        self.app.services['environments_store'] = fake_store
        status, body = self.app.handle(Request('GET', BASE + '/cloud/cloud-test-1/viewport', {}, {}))
        self.assertEqual(status, 200)
        self.assertEqual(body['viewport_kind'], 'wpe_browser_viewport')
        self.assertIs(body['full_desktop_available'], False)
        status2, body2 = self.app.handle(Request('GET', BASE + '/cloud/cloud-test-1/status', {}, {}))
        self.assertEqual(status2, 200)
        self.assertEqual(body2['env_id'], 'cloud-test-1')


if __name__ == '__main__':
    unittest.main()
