"""FP1 paired App/Core regressions. Native endpoints use loopback fixtures only."""
import importlib.util
import json
from pathlib import Path
import sqlite3
import threading
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

FRONTEND = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('fp1_host_fixture', FRONTEND / 'tests/features/mimi_profiles/test_host.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)
from server.app import Request
from server.shared.transport import ApiError


class PairedProfiles(unittest.TestCase):
    setUp = fixtures.HostTests.setUp
    admit = fixtures.HostTests.admit
    bootstrap = fixtures.HostTests.bootstrap
    request = fixtures.HostTests.request

    def test_normal_profile_session_and_paginated_history_reads(self):
        for row in self.bootstrap()['routes']:
            sid = row['native_sid']
            client = self.host.native_for(self.identity).for_session(sid)
            self.assertEqual(client.open('GET', '/api/sessions/' + sid)['session']['id'], sid)
            self.assertEqual(client.open('GET', '/api/sessions/' + sid + '/messages?limit=1&offset=0&order=oldest')['session_id'], sid)
            self.assertEqual(self.request('target_role/sessions/' + sid + '/messages')[0], 200)

    def test_native_read_revocation_before_return_is_denied(self):
        for suffix in ('', '/messages', '/messages?limit=1&offset=0'):
            with self.subTest(suffix=suffix):
                row = self.host.provision(self.identity, 'mimi', 'revoke-' + suffix)
                sid = row['native_sid']
                native = self.host.clients[('fixture-owner', 'scope')][row['hermes_profile']]
                original = native.open_wire
                def revoke_after_read(*args, **kwargs):
                    response = original(*args, **kwargs)
                    self.host.call(self.identity, 'revoke', self.port, row['route_id'], row['revision'])
                    return response
                with patch.object(native, 'open_wire', revoke_after_read):
                    with self.assertRaises(ApiError) as caught:
                        self.host.native_for(self.identity).open('GET', '/api/sessions/' + sid + suffix)
                self.assertEqual(caught.exception.status, 403)

    def test_http_history_revocation_during_native_read_is_denied(self):
        row = self.host.provision(self.identity, 'mimi', 'http-revoke')
        native = self.host.clients[('fixture-owner', 'scope')][row['hermes_profile']]
        original = native.open_wire
        def revoke_after_read(*args, **kwargs):
            response = original(*args, **kwargs)
            self.host.call(self.identity, 'revoke', self.port, row['route_id'], row['revision'])
            return response
        with patch.object(native, 'open_wire', revoke_after_read):
            status, body = self.request('target_role/sessions/' + row['native_sid'] + '/messages')
        self.assertEqual(status, 403, body)
        self.assertNotIn('data', body)

    def test_generation_change_before_return_is_denied(self):
        # Local fake changes the final resolve observation. No Core DB mutation.
        row = self.host.provision(self.identity, 'mimi', 'generation')
        original = self.host.call
        count = 0
        def changed(identity, operation, *args, **kwargs):
            nonlocal count
            result = original(identity, operation, *args, **kwargs)
            if operation == 'resolve':
                count += 1
                if count > 1:
                    result = {**result, 'authorization_generation': result['authorization_generation'] + 1}
            return result
        with patch.object(self.host, 'call', changed):
            with self.assertRaises(ApiError) as caught:
                self.host.native_for(self.identity).open('GET', '/api/sessions/' + row['native_sid'] + '/messages')
        self.assertEqual(caught.exception.status, 403)

    def test_current_host_identity_revoked_during_read_is_denied(self):
        row = self.host.provision(self.identity, 'mimi', 'identity-revoked')
        native = self.host.clients[('fixture-owner', 'scope')][row['hermes_profile']]
        original = native.open_wire
        def revoke_identity(*args, **kwargs):
            response = original(*args, **kwargs)
            self.identity = {**self.identity, 'authenticated': False}
            return response
        with patch.object(native, 'open_wire', revoke_identity):
            with self.assertRaises(ApiError) as caught:
                self.host.native_for(self.identity).open('GET', '/api/sessions/' + row['native_sid'])
        self.assertEqual(caught.exception.status, 401)

    def test_group_native_operations_remain_explicitly_unbound(self):
        row = self.host.provision(self.identity, 'mimi', 'native-policy')
        sid = row['native_sid']
        client = self.host.native_for(self.identity)
        for method, path, body in (
            ('POST', '/api/sessions', {'id': 'reserved', 'title': 'Fixture'}),
            ('POST', '/api/sessions/' + sid + '/fork', {'id': 'reserved', 'title': 'Fixture'}),
            ('PATCH', '/api/sessions/' + sid, {'title': 'Fixture'}),
            ('DELETE', '/api/sessions/' + sid, None),
        ):
            with self.subTest(method=method, path=path):
                with self.assertRaises(ApiError) as caught:
                    client.open(method, path, body)
                self.assertEqual((caught.exception.status, caught.exception.code),
                                 (503, 'PROFILE_ROUTE_POLICY_UNAVAILABLE'))
        self.assertEqual(len(self.posts), 1)  # Only profile provisioning reached native.

    def test_native_read_failure_remains_failure(self):
        row = self.host.provision(self.identity, 'mimi', 'failure')
        self.history_fail.add(row['hermes_profile'])
        self.assertEqual(self.request('target_role/sessions/' + row['native_sid'] + '/messages')[0], 503)

    def test_group_default_assembly_binds_original_reserved_sid(self):
        body = {'name': 'Fixture group', 'members': [], 'request_key': 'group-original'}
        core = self.app.services['groups']['core']
        items = []
        for _ in range(2):
            status, response = self.app.handle(Request('POST', '/api/features/groups/items', {}, {'Cookie': 'synthetic=yes'}, body))
            self.assertEqual(status, 201)
            items.append(response['item'])
        self.assertEqual(items[0]['session_id'], items[1]['session_id'])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.host.call(self.identity, 'resolve', items[0]['session_id'])['native_sid'], items[0]['session_id'])


class WorkshopAssembly(unittest.TestCase):
    def test_native_request_query_lost_ack_and_unknown_keep_original_key(self):
        from deploy.mimi_cli.mimi_workshop import NativeWorkshop, stable_id
        from server.features.workshop_hold_stop.feature import register as hold_routes
        from server.features.workshop_redo.feature import register as redo_routes
        from server.app import App
        from server.shared.workshop_control import WorkshopError
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            scope = ('fixture-owner', 'scope')
            identity = dict(authenticated=True, principal=scope[0], profile=scope[1])
            profiles = SimpleNamespace(scope=lambda auth: scope if auth.get('authenticated') is True and (auth.get('principal'), auth.get('profile')) == scope else None,
                                       services={scope: SimpleNamespace(store=None)})
            native = SimpleNamespace(store=SimpleNamespace(lock=threading.Lock(), get=lambda table, key: {'id': key}))
            # Host constructor's read-only Git-root probe is isolated. No Git process.
            with patch('deploy.mimi_cli.mimi_workshop.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=str(root))):
                control = NativeWorkshop(core_host=SimpleNamespace(store=None), profile_host=profiles,
                    native=native, scope=scope, workspace=root, repo_id='fixture', journal_path=root / 'journal.db')
            task = {'task_id': 'task', 'current_attempt': 'attempt'}
            # Controlled native visibility. Production request-status implementation,
            # real journal and actual HTTP route functions execute unchanged.
            control._read = lambda auth: (1, {'task': task}, {}, [], [])
            app = App(services={'workshop_control': control, 'mimi_profiles': profiles,
                'workshop_setup': {'configured': True, 'repo_id': 'fixture'}, 'workshop_redo_repo_id': 'fixture'})
            app.set_auth_provider(lambda request: identity)
            hold_routes(app)
            redo_routes(app)
            def query(feature, operation, key):
                return app.handle(Request('GET', '/api/features/' + feature + '/request-status',
                    {'operation': [operation], 'task_id': ['task'], 'request_key': [key]}, {}))[1]
            for operation in ('hold', 'resume', 'stop', 'redo'):
                key = 'original-' + operation
                kind = 'workshop_redo.redo' if operation == 'redo' else operation
                opid = stable_id('native-control', list(scope), 'fixture', kind, key)
                plan = dict(task_id='task', scope_ref='s', principal_ref='p', attempt_id='attempt', generation=1, task_revision=1)
                with sqlite3.connect(control.journal_path) as db:
                    db.execute('INSERT INTO controls VALUES (?,?,?)', (opid, '{}', json.dumps(plan)))
                # Emulate dropping the acknowledged result at the caller.
                payload = dict(repo_id='fixture', task_id='task', request_key=key, operation=operation)
                control.call('workshop_request_status', payload, identity)
                for feature in ('workshop_hold_stop', 'workshop_redo'):
                    recovered = query(feature, operation, key)
                    self.assertEqual(recovered['request_key'], key)
                    self.assertEqual(recovered['operation_id'], opid)
                    self.assertEqual(recovered['status'], 'pending' if operation == 'redo' else 'acknowledged')
                    self.assertEqual(query(feature, operation, 'missing')['status'], 'unknown')
            key = 'original-collect'
            opid = stable_id('native-collect', list(scope), 'fixture', key)
            with sqlite3.connect(control.journal_path) as db:
                db.execute('INSERT INTO collections VALUES (?,?,?)',
                           (opid, json.dumps({'task_id': 'task'}), json.dumps({'status': 'pending'})))
            for feature in ('workshop_hold_stop', 'workshop_redo'):
                self.assertEqual(query(feature, 'collect', key), {'status': 'pending', 'request_key': key})
            with sqlite3.connect(control.journal_path) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM controls').fetchone()[0], 4)
                self.assertEqual(db.execute('SELECT count(*) FROM collections').fetchone()[0], 1)
            with self.assertRaises(WorkshopError):
                control.call('workshop_request_status', dict(payload, pid=123), identity)
            with self.assertRaises(WorkshopError):
                control.call('workshop_request_status', payload, dict(identity, profile='other'))


if __name__ == '__main__':
    unittest.main()
