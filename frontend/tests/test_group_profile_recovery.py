"""Original group operation identity across key normalization and parent rotation."""
import hashlib
from assisthub_core.contracts import canonical_json
import unittest
import test_group_profile_binding as fixtures
from server.shared.profiles_host import ProfilesHost
from server.shared.transport import ApiError


class Recovery(unittest.TestCase):
    setUp = fixtures.GroupProfiles.setUp
    admit = fixtures.GroupProfiles.admit
    api = fixtures.GroupProfiles.api
    create = fixtures.GroupProfiles.create
    revoke = fixtures.GroupProfiles.revoke

    def reconstruct(self):
        previous = self.host
        scope = ('fixture-owner', 'scope')
        self.host = ProfilesHost(self.core, selectors=previous.selectors,
            identity_for=previous.identity_for, scopes={scope: dict(
                bindings={'mimi': 'default', 'a3': 'maint'}, config_revision='fixture-v1',
                native_port=self.port, clients=previous.clients[scope],
                issuer_id='fixture', issuer_key=b'f' * 32)})
        self.app.services['mimi_profiles'] = self.host

    def rotate(self, parent, head='rotated_head'):
        route = self.host.call(self.identity, 'resolve', parent)
        self.rows[route['hermes_profile']][head] = {'id': head, 'parent_session_id': parent}
        self.host.call(self.identity, 'reconcile_lineage', self.port, route['route_id'],
                       route['native_sid'], head, route['revision'], lambda *args: True)

    def test_original_fork_receipt_survives_lost_ack_rotation_and_reconstruction(self):
        parent = self.host.provision(self.identity, 'mimi', 'parent')['native_sid']
        body = dict(name='Fork', parent_session_id=parent,
                    fork_basis='all_messages_at_fork', request_key=' fork ')
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.api('POST', 'sides', body)
        receipt = tuple(self.store.conn.execute(
            "SELECT operation_id,fingerprint,route_id FROM ui26_profile_creates WHERE request_key LIKE 'group:%'").fetchone())
        original_sid = self.effects[-1][2]['id']
        self.rotate(parent)
        self.reconstruct()
        recovered = self.api('POST', 'sides', body)[1]['item']
        self.assertEqual((recovered['state'], recovered['session_id']), ('active', original_sid))
        self.assertEqual(tuple(self.store.conn.execute(
            "SELECT operation_id,fingerprint,route_id FROM ui26_profile_creates WHERE request_key LIKE 'group:%'").fetchone()), receipt)
        self.assertEqual(self.rows['default'][original_sid]['parent_session_id'], parent)
        self.assertEqual(len(self.effects), 2)
        with self.assertRaises(ApiError) as caught:
            self.api('POST', 'sides', {**body, 'name': 'Conflicting'})
        self.assertEqual(caught.exception.code, 'REQUEST_KEY_REUSED')

    def test_pre_repair_receipt_fingerprint_is_retained_after_parent_rotation(self):
        parent = self.host.provision(self.identity, 'mimi', 'parent')['native_sid']
        original_parent = self.host.call(self.identity, 'resolve', parent)
        original_parent.pop('resolved_alias_sid')
        body = dict(name='Fork', parent_session_id=parent,
                    fork_basis='all_messages_at_fork', request_key='legacy-fork')
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.api('POST', 'sides', body)
        sid = self.effects[-1][2]['id']
        # Exact fingerprint encoding persisted by the pre-repair binding code.
        legacy_hash = hashlib.sha256(canonical_json(
            ['create', 'mimi', 'Fork', sid, original_parent]).encode()).hexdigest()
        with self.store._lock:
            self.store.conn.execute("UPDATE ui26_profile_creates SET fingerprint=? WHERE request_key LIKE 'group:%'", (legacy_hash,))
            self.store.conn.commit()
        self.rotate(parent)
        self.reconstruct()
        self.assertEqual(self.api('POST', 'sides', body)[1]['item']['session_id'], sid)
        saved = self.store.conn.execute("SELECT fingerprint FROM ui26_profile_creates WHERE request_key LIKE 'group:%'").fetchone()[0]
        self.assertEqual(saved, legacy_hash)
        self.assertEqual(len(self.effects), 2)

    def test_pending_fork_first_effect_after_rotation_uses_original_parent_alias(self):
        parent = self.host.provision(self.identity, 'a3', 'parent')['native_sid']
        body = dict(name='Fork', parent_session_id=parent,
                    fork_basis='all_messages_at_fork', request_key='pending')
        self.fail_read = True
        with self.assertRaises(ApiError):
            self.api('POST', 'sides', body)
        self.fail_read = False
        self.rotate(parent)
        self.reconstruct()
        result = self.api('POST', 'sides', body)[1]['item']
        self.assertEqual(self.effects[-1][1], '/maint/api/sessions/' + parent + '/fork')
        self.assertEqual(self.rows['maint'][result['session_id']]['parent_session_id'], parent)
        self.assertEqual(len(self.effects), 2)

    def test_rotation_during_fork_io_keeps_current_authority_and_original_provenance(self):
        parent = self.host.provision(self.identity, 'mimi', 'parent')['native_sid']
        self.during = lambda: self.rotate(parent)
        item = self.api('POST', 'sides', dict(name='Fork', parent_session_id=parent,
            fork_basis='all_messages_at_fork', request_key='inflight'))[1]['item']
        self.assertEqual(item['state'], 'active')
        self.assertEqual(self.rows['default'][item['session_id']]['parent_session_id'], parent)
        self.assertEqual(len(self.effects), 2)

    def test_normalized_create_delete_keys_survive_unknown_and_host_reconstruction(self):
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.create(' original ')
        self.reconstruct()
        item = self.create(' original ')
        self.assertEqual(self.create(' original ')['session_id'], item['session_id'])
        with self.assertRaises(ApiError) as caught:
            self.create(' original ', name='Conflicting')
        self.assertEqual(caught.exception.code, 'REQUEST_KEY_REUSED')
        body = dict(expected_version=1, request_key=' delete ')
        self.lose = 'DELETE'
        with self.assertRaises(ApiError):
            self.api('DELETE', 'items/' + item['resource_id'], body)
        self.reconstruct()
        self.api('DELETE', 'items/' + item['resource_id'], body)
        self.reconstruct()
        self.api('DELETE', 'items/' + item['resource_id'], body)
        self.assertTrue(self.host.call(self.identity, 'group_delete_receipt', self.port, item['session_id'], 'delete'))
        self.assertEqual([e[0] for e in self.effects], ['POST', 'DELETE'])
        keys = {row[0] for row in self.store.conn.execute('SELECT request_key FROM ui26_group_requests')}
        self.assertEqual(keys, {'original', 'delete'})
        with self.assertRaises(ApiError) as caught:
            self.api('DELETE', 'items/' + item['resource_id'], {**body, 'expected_version': 2})
        self.assertEqual(caught.exception.code, 'REQUEST_KEY_REUSED')

    def test_pre_repair_normalized_pending_and_deleted_split_states_recover(self):
        core = self.app.services['groups']['core']
        reserved = core.call('reserve', dict(kind='group', name='Group', members=[],
            request_key=' original '), self.identity)
        item = self.create(' original ')
        self.assertEqual(item['session_id'], reserved['session_id'])
        body = dict(expected_version=1, request_key=' delete ')
        core.call('delete', {**body, 'resource_id': item['resource_id']}, self.identity)
        self.assertIn(item['session_id'], self.rows['default'])
        self.api('DELETE', 'items/' + item['resource_id'], body)
        self.api('DELETE', 'items/' + item['resource_id'], body)
        self.assertNotIn(item['session_id'], self.rows['default'])
        self.assertEqual([e[0] for e in self.effects], ['POST', 'DELETE'])

    def test_configuration_change_denies_retained_fork_recovery(self):
        parent = self.host.provision(self.identity, 'mimi', 'parent')['native_sid']
        body = dict(name='Fork', parent_session_id=parent,
                    fork_basis='all_messages_at_fork', request_key='fork')
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.api('POST', 'sides', body)
        self.reconstruct()
        self.host.services[('fixture-owner', 'scope')].config_revision = 'changed-config'
        with self.assertRaises(ApiError) as caught:
            self.api('POST', 'sides', body)
        self.assertEqual(caught.exception.code, 'CONFIG_CHANGED')
        self.assertEqual(len(self.effects), 2)

    def test_rotated_parent_revocation_still_denies_unknown_recovery(self):
        parent = self.host.provision(self.identity, 'mimi', 'parent')['native_sid']
        body = dict(name='Fork', parent_session_id=parent,
                    fork_basis='all_messages_at_fork', request_key='fork')
        self.lose = 'POST'
        with self.assertRaises(ApiError):
            self.api('POST', 'sides', body)
        self.rotate(parent)
        self.revoke(parent)
        self.reconstruct()
        with self.assertRaises(ApiError) as caught:
            self.api('POST', 'sides', body)
        self.assertEqual(caught.exception.status, 403)
        self.assertEqual(len(self.effects), 2)
        self.assertEqual(self.api('GET')[1]['items'], [])


if __name__ == '__main__':
    unittest.main()
