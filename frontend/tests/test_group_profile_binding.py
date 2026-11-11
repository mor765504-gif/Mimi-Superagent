"""Normal paired Core/App/profile assembly with loopback native effects."""
import copy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from server.app import Request
from server.shared.transport import ApiError

FRONTEND = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('group_profile_fixture', FRONTEND / 'tests/features/mimi_profiles/test_host.py')
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


class GroupProfiles(unittest.TestCase):
    admit = fixtures.HostTests.admit

    def setUp(self):
        fixtures.HostTests.setUp(self)
        self.effects = []
        self.lose = None
        self.during = None
        self.fail_read = False
        handler = self.native.RequestHandlerClass
        original_get = handler.do_GET
        parent = self
        def get(native):
            if parent.fail_read:
                native.answer(503, {})
            else:
                original_get(native)
        def effect(native):
            parts = native.path.strip('/').split('/')
            profile = parts[0]
            sid = parts[3] if len(parts) > 3 else None
            body = json.loads(native.rfile.read(int(native.headers.get('Content-Length', '0'))) or b'{}')
            method = native.command
            parent.effects.append((method, native.path, copy.deepcopy(body)))
            rows = parent.rows[profile]
            if method == 'POST':
                target = body['id']
                if target in rows:
                    native.answer(409, {})
                    return
                row = {'id': target, 'title': body.get('title', '')}
                if native.path.endswith('/fork'):
                    if sid not in rows:
                        native.answer(404, {})
                        return
                    row['parent_session_id'] = sid
                rows[target] = row
                result = {'session': row}
            elif method == 'PATCH':
                rows[sid]['title'] = body['title']
                result = {'session': rows[sid]}
            else:
                rows.pop(sid, None)
                result = {'id': sid, 'deleted': True}
            if parent.during:
                callback, parent.during = parent.during, None
                callback()
            if parent.lose == method:
                parent.lose = None
                native.connection.shutdown(2)
                native.connection.close()
                return
            native.answer(200, result)
        handler.do_GET = get
        handler.do_POST = handler.do_PATCH = handler.do_DELETE = effect

    def api(self, method, suffix='items', body=None, identity=None):
        request = Request(method, '/api/features/groups/' + suffix, {}, {'Cookie': 'synthetic=yes'}, body)
        if identity is None:
            return self.app.handle(request)
        with patch.object(self.app, 'auth_provider', return_value=identity):
            return self.app.handle(request)

    def create(self, key='create', **extra):
        return self.api('POST', body={'name': 'Group', 'members': [], 'request_key': key, **extra})[1]['item']

    def revoke(self, sid):
        route = self.host.call(self.identity, 'resolve', sid)
        self.host.call(self.identity, 'revoke', self.port, route['route_id'], route['revision'])

    def test_create_rename_delete_and_original_replays(self):
        item = self.create()
        sid, rid = item['session_id'], item['resource_id']
        self.assertEqual(self.create()['session_id'], sid)
        rename = dict(name='New', expected_version=1, request_key='rename')
        self.api('PATCH', 'items/' + rid, rename)
        self.api('PATCH', 'items/' + rid, rename)
        delete = dict(expected_version=2, request_key='delete')
        self.api('DELETE', 'items/' + rid, delete)
        self.api('DELETE', 'items/' + rid, delete)
        self.assertEqual([x[0] for x in self.effects], ['POST', 'PATCH', 'DELETE'])
        with self.assertRaises(ApiError):
            self.host.call(self.identity, 'resolve', sid)
        self.assertEqual(self.api('GET')[1]['items'], [])

    def test_fork_inherits_maint_parent_without_new_browser_fields(self):
        parent = self.host.provision(self.identity, 'a3', 'parent')['native_sid']
        body = dict(name='Fork', parent_session_id=parent, fork_basis='all_messages_at_fork', request_key='fork')
        item = self.api('POST', 'sides', body)[1]['item']
        self.assertEqual(self.api('POST', 'sides', body)[1]['item']['session_id'], item['session_id'])
        route = self.host.call(self.identity, 'resolve', item['session_id'])
        self.assertEqual(route['hermes_profile'], 'maint')
        self.assertEqual(self.rows['maint'][item['session_id']]['parent_session_id'], parent)
        self.assertEqual(len(self.effects), 2)

    def test_create_lost_ack_and_unknown_readback_do_not_repeat_effect(self):
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.create()
        self.fail_read = True
        with self.assertRaises(ApiError):
            self.create()
        self.assertEqual(len(self.effects), 1)
        self.fail_read = False
        item = self.create()
        self.assertEqual(item['state'], 'active')
        self.assertEqual(len(self.effects), 1)

    def test_fork_lost_ack_uses_original_child_sid(self):
        parent = self.host.provision(self.identity, 'mimi', 'parent')['native_sid']
        body = dict(name='Fork', parent_session_id=parent, fork_basis='all_messages_at_fork', request_key='fork')
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.api('POST', 'sides', body)
        item = self.api('POST', 'sides', body)[1]['item']
        self.assertEqual(self.effects[-1][2]['id'], item['session_id'])
        self.assertEqual(len(self.effects), 2)

    def test_rename_delete_lost_ack_reconcile_readback(self):
        item = self.create()
        rid = item['resource_id']
        for method, body in [('PATCH', dict(name='New', expected_version=1, request_key='rename')),
                             ('DELETE', dict(expected_version=2, request_key='delete'))]:
            self.lose = method
            with self.assertRaises(ApiError):
                self.api(method, 'items/' + rid, body)
            self.api(method, 'items/' + rid, body)
        self.assertEqual([x[0] for x in self.effects], ['POST', 'PATCH', 'DELETE'])

    def test_native_create_revoke_before_activation_denies_retry(self):
        def revoke_child():
            route = self.host.bindings(self.identity)['routes'][0]
            self.host.call(self.identity, 'revoke', self.port, route['route_id'], route['revision'])
        self.during = revoke_child
        with self.assertRaises(ApiError):
            self.create()
        with self.assertRaises(ApiError):
            self.create()
        self.assertEqual(len(self.effects), 1)
        self.assertEqual(self.api('GET')[1]['items'], [])

    def test_parent_revocation_after_fork_prevents_activation(self):
        parent = self.host.provision(self.identity, 'a3', 'parent')['native_sid']
        self.during = lambda: self.revoke(parent)
        body = dict(name='Fork', parent_session_id=parent, fork_basis='all_messages_at_fork', request_key='fork')
        for _ in range(2):
            with self.assertRaises(ApiError):
                self.api('POST', 'sides', body)
        self.assertEqual(len(self.effects), 2)

    def test_metadata_revocation_denies_effect_and_response(self):
        for method in ('PATCH', 'DELETE'):
            item = self.create(key='metadata-' + method)
            self.revoke(item['session_id'])
            body = dict(expected_version=1, request_key='denied-' + method)
            if method == 'PATCH':
                body['name'] = 'Denied'
            before = len(self.effects)
            with self.assertRaises(ApiError):
                self.api(method, 'items/' + item['resource_id'], body)
            self.assertEqual(len(self.effects), before)

    def test_core_progress_and_revocation_during_rename_read(self):
        item = self.create()
        sid = item['session_id']
        client = self.host.clients[('fixture-owner', 'scope')]['default']
        original = client.open
        def read_then_revoke(method, path, *args, **kwargs):
            result = original(method, path, *args, **kwargs)
            if method == 'GET':
                self.revoke(sid)
            return result
        with patch.object(client, 'open', read_then_revoke):
            with self.assertRaises(ApiError):
                self.api('PATCH', 'items/' + item['resource_id'], dict(name='Denied', expected_version=1, request_key='denied'))
        self.assertEqual([e[0] for e in self.effects], ['POST'])

    def test_host_reconstruction_recovers_retained_create_attempt(self):
        from server.shared.profiles_host import ProfilesHost
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.create()
        previous = self.host
        scope = ('fixture-owner', 'scope')
        self.host = ProfilesHost(self.core, selectors=previous.selectors,
            identity_for=previous.identity_for, admission_transport=self.admit,
            scopes={scope: dict(bindings={'mimi': 'default', 'a3': 'maint'},
                config_revision='fixture-v1', native_port=self.port,
                clients=previous.clients[scope], issuer_id='fixture', issuer_key=b'f' * 32)})
        self.app.services['mimi_profiles'] = self.host
        self.assertEqual(self.create()['state'], 'active')
        self.assertEqual(len(self.effects), 1)

    def test_concurrent_metadata_revision_projects_latest_title(self):
        item = self.create()
        core = self.app.services['groups']['core']
        def newer_title():
            core.call('update', dict(resource_id=item['resource_id'], name='Latest',
                expected_version=2, request_key='newer'), self.identity)
        self.during = newer_title
        result = self.api('PATCH', 'items/' + item['resource_id'],
            dict(name='Earlier', expected_version=1, request_key='earlier'))[1]['item']
        self.assertEqual(result['name'], 'Latest')
        self.assertEqual(self.rows['default'][item['session_id']]['title'], 'Latest')
        self.assertEqual([e[0] for e in self.effects], ['POST', 'PATCH', 'PATCH'])

    def test_effect_revocation_preserves_unknown_without_repeating(self):
        for method in ('PATCH', 'DELETE'):
            item = self.create(key='inflight-' + method)
            self.during = lambda: self.revoke(item['session_id'])
            body = dict(expected_version=1, request_key='inflight-' + method + '-effect')
            if method == 'PATCH':
                body['name'] = 'Changed'
            count = len(self.effects)
            for _ in range(2):
                with self.assertRaises(ApiError):
                    self.api(method, 'items/' + item['resource_id'], body)
            self.assertEqual(len(self.effects), count + 1)

    def test_concurrent_same_requests_have_one_native_effect(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(4) as pool:
            items = list(pool.map(lambda _: self.create(), range(4)))
        self.assertEqual(len({item['session_id'] for item in items}), 1)
        item = items[0]
        for method, body in [('PATCH', dict(name='New', expected_version=1, request_key='rename')),
                             ('DELETE', dict(expected_version=2, request_key='delete'))]:
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda _: self.api(method, 'items/' + item['resource_id'], body), range(4)))
        self.assertEqual([e[0] for e in self.effects], ['POST', 'PATCH', 'DELETE'])

    def test_browser_binding_fields_and_cross_owner_parent_denied(self):
        with self.assertRaises(ApiError):
            self.create(bot_id='a3')
        with self.assertRaises(ApiError):
            self.api('POST', 'sides', dict(name='Fork', parent_session_id='unowned', fork_basis='all_messages_at_fork', request_key='bad'))
        self.assertEqual(self.effects, [])


if __name__ == '__main__':
    unittest.main()
