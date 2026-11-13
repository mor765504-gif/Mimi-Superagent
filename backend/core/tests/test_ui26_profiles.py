"""Controlled service authentication fixtures, NOT socket/UID proof.

All Store/native/body/key data is synthetic. No native code, network or provider.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
from unittest.mock import patch
import unittest

from assisthub_core import contracts
from assisthub_core.contracts import canonical_json
from assisthub_core.store import Store, MIGRATIONS, _split_sql_statements
from assisthub_core.ui26_profiles import ProfilesService, ProfileError, NativeReadback


class ProfilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'db', self.root/'blobs')
        self.port = object()  # injected trusted composition fixture, not a UID
        self.now = 1000
        self.service = self.make()

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def make(self, **overrides):
        options = dict(principal='owner', core_profile='default', bindings={'mimi': 'default', 'a3': 'maint'},
                       config_revision='config1', native_port=self.port,
                       issuer_id='core-ui26', issuer_key=b'synthetic-purpose-isolated-key-32bytes', clock=lambda: self.now)
        options.update(overrides)
        return ProfilesService(self.store, **options)

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(ProfileError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def active(self, bot='mimi', key='create'):
        r = self.service.reserve(bot, key)
        a = self.service.mark_native_attempt(self.port, r['route_id'], r['revision'])
        obs = NativeReadback(a['route_id'], a['attempt_id'], a['native_sid'], a['hermes_profile'], 'created')
        return self.service.complete_native(self.port, obs, a['revision'])

    def issue(self, r, key='turn', **kwargs):
        sid = r['native_sid']
        return self.service.issue_turn(self.port, key, sid, 'POST', '/api/sessions/'+sid+'/chat',
                                       b'{"message":"private synthetic text"}', **kwargs)

    def admit(self, e, **overrides):
        c = e['claims']
        options = dict(native_sid=c['native_sid'], hermes_profile=c['hermes_profile'],
                       method=c['method'], path=c['path'], body=b'{"message":"private synthetic text"}')
        options.update(overrides)
        return self.service.admit_turn(self.port, e, **options)

    def reopen(self):
        self.store.close()
        self.store = Store(self.root/'db', self.root/'blobs')
        self.service = self.make()

    def test_concurrent_reserve_bootstrap_and_reopen(self):
        self.assertEqual(self.service.bindings()['routes'], [])
        def reserve(_):
            return self.service.reserve('mimi', 'same', title='Title')
        with ThreadPoolExecutor(max_workers=8) as pool:
            receipts = list(pool.map(reserve, range(24)))
        self.assertTrue(all(x == receipts[0] for x in receipts))
        self.error('REQUEST_KEY_REUSED', self.service.reserve, 'mimi', 'same', title='Changed')
        self.error('REQUEST_KEY_REUSED', self.service.reserve, 'a3', 'same', title='Title')
        with ThreadPoolExecutor(max_workers=8) as pool:
            boots = list(pool.map(lambda i: self.service.bootstrap('mimi', 'b'+str(i)), range(24)))
        self.assertEqual(len({r['route_id'] for r in boots}), 1)
        self.assertNotEqual(boots[0]['route_id'], receipts[0]['route_id'])
        target = self.service.reservation(self.port, receipts[0]['route_id'])
        self.reopen()
        self.assertEqual(self.service.reservation(self.port, target['route_id']), target)
        self.assertEqual(self.service.reserve('mimi', 'same', title='Title'), receipts[0])
        self.assertEqual(self.service.bootstrap('mimi', 'new-key')['route_id'], boots[0]['route_id'])
        self.assertEqual(self.service.bindings()['allowed_sessions'], [])

    def test_lost201_unknown_then_recovery_and_lost_activation_reply(self):
        r = self.service.reserve('mimi', 'k')
        a = self.service.mark_native_attempt(self.port, r['route_id'], r['revision'])
        self.reopen()  # native 201 lost before activation; durable reservation survives
        again = self.service.reserve('mimi', 'k')
        self.assertEqual(again['state'], 'unknown_native_outcome')
        self.assertEqual(self.service.mark_native_attempt(self.port, r['route_id'], a['revision']), a)
        obs = NativeReadback(a['route_id'], a['attempt_id'], a['native_sid'], 'default', 'unknown')
        unknown = self.service.complete_native(self.port, obs, a['revision'])
        self.error('ROUTE_UNAVAILABLE', self.service.resolve, a['native_sid'])
        self.error('ROUTE_UNAVAILABLE', self.issue, dict(native_sid=a['native_sid']))
        recovery = NativeReadback(a['route_id'], a['attempt_id'], a['native_sid'], 'default', 'owned_readback')
        active = self.service.complete_native(self.port, recovery, unknown['revision'])
        self.reopen()  # activation reply lost; same operation already active
        self.assertEqual(self.service.reserve('mimi', 'k')['native_sid'], a['native_sid'])
        self.assertEqual(self.service.resolve(a['native_sid']), {**active, 'resolved_alias_sid': a['native_sid']})
        self.assertEqual(self.service.bindings()['allowed_sessions'], [a['native_sid']])

    def test_unattempted_collision_mismatch_and_revoked_activation(self):
        r = self.service.reserve('mimi', 'k')
        target = self.service.reservation(self.port, r['route_id'])
        obs = NativeReadback(r['route_id'], None, target['native_sid'], 'default', 'owned_readback')
        self.error('NATIVE_NOT_ATTEMPTED', self.service.complete_native, self.port, obs, 1)
        self.error('TRUSTED_READBACK_REQUIRED', self.service.complete_native, self.port, {'verified': True}, 1)
        a = self.service.mark_native_attempt(self.port, r['route_id'], 1)
        for sid, profile in (('foreign', 'default'), (a['native_sid'], 'maint')):
            obs = NativeReadback(r['route_id'], a['attempt_id'], sid, profile, 'created')
            self.error('READBACK_MISMATCH', self.service.complete_native, self.port, obs, a['revision'])
        obs = NativeReadback(r['route_id'], a['attempt_id'], a['native_sid'], 'default', 'collision')
        conflict = self.service.complete_native(self.port, obs, a['revision'])
        self.assertEqual(conflict['state'], 'conflict')
        self.error('ROUTE_UNAVAILABLE', self.service.resolve, a['native_sid'])
        r = self.service.reserve('mimi', 'second')
        a = self.service.mark_native_attempt(self.port, r['route_id'], 1)
        revoked = self.service.revoke(self.port, r['route_id'], a['revision'])
        obs = NativeReadback(r['route_id'], a['attempt_id'], a['native_sid'], 'default', 'created')
        self.error('REVISION_CONFLICT', self.service.complete_native, self.port, obs, a['revision'])
        self.error('ROUTE_UNAVAILABLE', self.service.complete_native, self.port, obs, revoked['revision'])

    def test_scope_config_and_no_fallback(self):
        m, a = self.active(), self.active('a3', 'a3')
        self.assertEqual((m['hermes_profile'], a['hermes_profile']), ('default', 'maint'))
        for s in (self.make(principal='other'), self.make(core_profile='other')):
            self.error('ROUTE_NOT_FOUND', s.resolve, m['native_sid'])
            foreign = s.reserve('mimi', 'create')
            self.assertNotEqual(foreign['route_id'], m['route_id'])
        removed = self.make(bindings={'a3': 'maint'}, config_revision='config2')
        self.error('PROFILE_UNAVAILABLE', removed.resolve, m['native_sid'])
        self.assertEqual(removed.resolve(a['native_sid'])['hermes_profile'], 'maint')
        self.assertNotIn(m['native_sid'], removed.bindings()['allowed_sessions'])
        self.assertFalse(next(r for r in removed.bindings()['routes'] if r['route_id'] == m['route_id'])['available'])
        self.error('SESSION_UNAVAILABLE', self.service.resolve, 'unknown')
        self.error('PROFILE_UNAVAILABLE', self.service.reserve, 'other', 'other')
        self.error('INVALID_CONFIG', self.make, bindings={'mimi': 'maint'})
        self.error('INVALID_CONFIG', self.make, bindings={'a4': 'default'})
        self.error('NATIVE_PORT_REQUIRED', self.service.reservation, {'peer_uid': 0}, m['route_id'])
        with self.assertRaises(TypeError):
            self.service.reserve('mimi', 'evil', principal='attacker')
        with self.assertRaises(TypeError):
            self.service.reserve('mimi', 'evil', native_sid='foreign')

    def test_aliases_collision_revision_and_revocation_during_verifier(self):
        m, a = self.active(), self.active('a3', 'a3')
        denied = lambda *args: False
        self.error('LINEAGE_UNVERIFIED', self.service.reconcile_lineage, self.port, m['route_id'], m['native_sid'], 'rotation', m['revision'], denied)
        self.error('ALIAS_CONFLICT', self.service.reconcile_lineage, self.port, m['route_id'], m['native_sid'], a['native_sid'], m['revision'], lambda *args: True)
        updated = self.service.reconcile_lineage(self.port, m['route_id'], m['native_sid'], 'rotation', m['revision'], lambda *args: True)
        self.assertEqual(self.service.resolve('rotation')['route_id'], m['route_id'])
        self.assertEqual(self.service.resolve('rotation')['native_sid'], 'rotation')
        self.assertEqual(updated['revision'], m['revision'] + 1)
        self.assertIn('rotation', self.service.bindings()['allowed_sessions'])
        def revoke(*args):
            # Verifier work is outside lock/transaction, can observe revoke.
            self.service.revoke(self.port, m['route_id'], updated['revision'])
            return True
        self.error('ROUTE_UNAVAILABLE', self.service.reconcile_lineage, self.port, m['route_id'], 'rotation', 'raced', updated['revision'], revoke)
        self.assertIsNone(self.store.conn.execute("SELECT native_sid FROM ui26_profile_aliases WHERE native_sid='raced'").fetchone())
        self.error('ROUTE_UNAVAILABLE', self.service.resolve, 'rotation')
        self.reopen()
        self.error('ROUTE_UNAVAILABLE', self.service.resolve, m['native_sid'])

    def test_admitted_rotation_continuity_current_head_restart_and_revocation(self):
        r = self.active()
        original = r['native_sid']
        target = self.service.reservation(self.port, r['route_id'])
        e = self.issue(r)
        admitted = self.admit(e)
        oid = admitted['operation_id']
        def verify(snapshot, parent, child):
            self.assertEqual(snapshot['effective_native_sid'], parent)
            self.assertEqual(snapshot['reserved_native_sid'], original)
            self.assertFalse(self.store.conn.in_transaction)
            return True
        current = self.service.reconcile_lineage(self.port, r['route_id'], original, 'next-head', r['revision'], verify)
        self.assertEqual(current['authorization_generation'], r['authorization_generation'])
        validated = self.service.validate_operation(self.port, oid)
        self.assertEqual(validated['effective_native_sid'], 'next-head')
        self.assertEqual(validated['native_sid'], original)  # issued request remains immutable
        self.assertEqual(validated['path'], e['claims']['path'])
        self.service.record_outcome(self.port, oid, state='unknown')
        self.error('REVISION_CONFLICT', self.admit, e)  # old envelope cannot authorize another execution
        self.error('REVISION_CONFLICT', self.service.reconcile_lineage, self.port, r['route_id'], original, 'next-head', r['revision'], verify)
        self.error('LINEAGE_HEAD_CONFLICT', self.service.reconcile_lineage, self.port, r['route_id'], original, 'sibling', current['revision'], verify)
        self.error('ALIAS_CONFLICT', self.service.reconcile_lineage, self.port, r['route_id'], 'next-head', original, current['revision'], verify)
        self.reopen()
        binding = self.service.bindings()
        self.assertEqual(binding['routes'][0]['native_sid'], 'next-head')
        self.assertEqual(set(binding['allowed_sessions']), {original, 'next-head'})
        self.assertEqual(self.service.resolve(original)['native_sid'], 'next-head')
        self.assertEqual(self.service.reservation(self.port, r['route_id'])['native_sid'], target['native_sid'])
        self.assertEqual(self.service.reserve('mimi', 'create')['native_sid'], 'next-head')
        self.assertEqual(self.service.validate_operation(self.port, oid)['state'], 'unknown')
        self.service.record_outcome(self.port, oid, state='completed', result_ref='core-ref:rotation-result')
        self.assertEqual(self.service.validate_operation(self.port, oid)['state'], 'completed')
        self.error('ROUTE_NOT_FOUND', self.make(principal='foreign').resolve, 'next-head')
        self.error('CONFIG_CHANGED', self.make(config_revision='next-config').validate_operation, self.port, oid)
        self.error('PROFILE_UNAVAILABLE', self.make(bindings={}).validate_operation, self.port, oid)
        self.error('TURN_REQUEST_MISMATCH', self.admit, e, native_sid='next-head', path='/api/sessions/next-head/chat')
        revoked = self.service.revoke(self.port, r['route_id'], current['revision'])
        self.assertEqual(revoked['authorization_generation'], r['authorization_generation'] + 1)
        for sid in (original, 'next-head'):
            self.error('ROUTE_UNAVAILABLE', self.service.resolve, sid)
        self.error('ROUTE_UNAVAILABLE', self.service.validate_operation, self.port, oid)
        self.assertEqual(self.service.bindings()['allowed_sessions'], [])

    def test_lineage_stale_verifier_cannot_supersede_new_head(self):
        r = self.active()
        def race(snapshot, parent, child):
            self.service.reconcile_lineage(self.port, r['route_id'], parent, 'winner', r['revision'], lambda *args: True)
            return True
        self.error('REVISION_CONFLICT', self.service.reconcile_lineage, self.port, r['route_id'], r['native_sid'], 'loser', r['revision'], race)
        self.assertEqual(self.service.resolve(r['native_sid'])['native_sid'], 'winner')
        self.error('SESSION_UNAVAILABLE', self.service.resolve, 'loser')

    def test_valid_admission_concurrent_replay_and_restart_unknown(self):
        r = self.active()
        e = self.issue(r)
        self.assertEqual(self.issue(r), e)
        self.reopen()
        self.assertEqual(self.issue(r), e)
        self.error('TURN_NOT_ADMITTED', self.service.validate_operation, self.port, e['claims']['operation_id'])
        def admit(_):
            try:
                return self.admit(e)
            except ProfileError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=8) as pool:
            receipts = list(pool.map(admit, range(16)))
        self.assertEqual(sum(isinstance(x, dict) for x in receipts), 1)
        self.assertEqual(receipts.count('TURN_REPLAY'), 15)
        oid = e['claims']['operation_id']
        self.service.record_outcome(self.port, oid, state='unknown')
        self.reopen()
        self.error('TURN_REPLAY', self.admit, e)
        self.error('TURN_ALREADY_ADMITTED', self.issue, r)
        self.now = 5000  # Admission TTL is not a cold-recovery authorization cache.
        self.assertEqual(self.service.validate_operation(self.port, oid)['state'], 'unknown')
        self.service.record_outcome(self.port, oid, state='completed', result_ref='core-ref:test')
        self.assertEqual(self.service.validate_operation(self.port, oid)['result_ref'], 'core-ref:test')
        self.error('OUTCOME_CONFLICT', self.service.record_outcome, self.port, oid, state='unknown')

    def test_tamper_wrong_purpose_signature_expiry_request_scope(self):
        r = self.active()
        e = self.issue(r)
        for field, value in [('principal', 'foreign'), ('purpose', 'school'), ('audience', 'p34'),
                             ('hermes_profile', 'maint'), ('revision', 99), ('authorization_generation', 99), ('operation_id', 'made-up')]:
            bad = deepcopy(e)
            bad['claims'][field] = value
            self.error('INVALID_SIGNATURE', self.admit, bad)
        # Even a correctly signed wrong purpose cannot pass purpose/ledger checks.
        bad = deepcopy(e)
        bad['claims']['purpose'] = 'school'
        bad['signature'] = hmac.new(b'synthetic-purpose-isolated-key-32bytes', canonical_json(bad['claims']).encode(), hashlib.sha256).hexdigest()
        self.error('INVALID_PURPOSE', self.admit, bad)
        for changes in ({'body': b'changed'}, {'hermes_profile': 'maint'},
                        {'native_sid': 'foreign', 'path': '/api/sessions/foreign/chat'},
                        {'path': '/api/sessions/'+r['native_sid']+'/chat/stream'}):
            self.error('TURN_REQUEST_MISMATCH', self.admit, e, **changes)
        foreign = self.make(principal='other')
        self.error('TURN_SCOPE_MISMATCH', foreign.admit_turn, self.port, e, r['native_sid'], 'default', e['claims']['method'], e['claims']['path'], b'{"message":"private synthetic text"}')
        self.error('REQUEST_KEY_REUSED', self.service.issue_turn, self.port, 'turn', r['native_sid'], 'POST', e['claims']['path'], b'changed')
        self.now = 1060
        self.error('TURN_EXPIRED', self.admit, e)
        self.error('TURN_EXPIRED', self.issue, r)
        self.now = 999
        self.error('TURN_EXPIRED', self.admit, e)
        self.error('INVALID_SIGNATURE', self.service.admit_turn, self.port, {'claims': {}, 'signature': 'bad'}, r['native_sid'], 'default', 'POST', e['claims']['path'], b'body')

    def test_expiry_is_checked_after_waiting_for_writer_fence(self):
        r = self.active()
        e = self.issue(r)
        ready = threading.Event()
        compare = hmac.compare_digest
        def compared(*args):
            result = compare(*args)
            ready.set()
            return result
        # A real Store fence delays admission across expiry. No alternate DB.
        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch('assisthub_core.ui26_profiles.hmac.compare_digest', compared):
                with self.store._lock:
                    future = pool.submit(self.admit, e)
                    self.assertTrue(ready.wait(2))
                    self.now = 1061
                self.error('TURN_EXPIRED', future.result)
        self.assertEqual(self.store.conn.execute('SELECT state FROM ui26_profile_turns').fetchone()[0], 'issued')

    def test_current_revision_config_revoke_and_effect_release(self):
        r = self.active()
        e = self.issue(r)
        updated = self.service.reconcile_lineage(self.port, r['route_id'], r['native_sid'], 'rotation', r['revision'], lambda *a: True)
        self.error('REVISION_CONFLICT', self.admit, e)
        self.error('STALE_SESSION', self.issue, r, 'old-head')
        r = updated
        e2 = self.issue(r, 'next')
        self.admit(e2)
        e3 = self.issue(r, 'pending')
        changed = self.make(config_revision='config2')
        c = e3['claims']
        self.error('CONFIG_CHANGED', changed.admit_turn, self.port, e3, r['native_sid'], 'default', c['method'], c['path'], b'{"message":"private synthetic text"}')
        self.service.revoke(self.port, r['route_id'], updated['revision'])
        self.error('ROUTE_UNAVAILABLE', self.admit, e3)
        self.assertEqual(self.store.conn.execute('SELECT state FROM ui26_profile_turns WHERE operation_id=?', (c['operation_id'],)).fetchone()[0], 'invalidated')
        self.error('ROUTE_UNAVAILABLE', self.service.validate_operation, self.port, e2['claims']['operation_id'])
        self.assertEqual(self.service.bindings()['allowed_sessions'], [])
        # Retain admitted/unknown evidence after revoke, no safe resend/release.
        self.service.record_outcome(self.port, e2['claims']['operation_id'], state='unknown')
        self.error('ROUTE_UNAVAILABLE', self.service.validate_operation, self.port, e2['claims']['operation_id'])

    def test_optional_issuer_and_no_secret_body_envelope_projection(self):
        s = self.make(issuer_id=None, issuer_key=None)
        self.assertFalse(s.bindings()['issuer_configured'])
        r = self.active()
        self.error('ISSUER_UNCONFIGURED', s.issue_turn, self.port, 'key', r['native_sid'], 'POST', '/api/sessions/'+r['native_sid']+'/chat', b'body')
        e = self.issue(r)
        public = canonical_json(self.service.bindings())
        stored = canonical_json([tuple(x) for x in self.store.conn.execute('SELECT * FROM ui26_profile_turns')])
        for secret in ('private synthetic text', 'synthetic-purpose-isolated-key-32bytes', e['signature']):
            self.assertNotIn(secret, public)
            self.assertNotIn(secret, stored)
        for field in ('nonce', 'body_digest', 'claims', 'signature', 'attempt_id', 'principal'):
            self.assertNotIn('"'+field+'"', public)
        self.error('NATIVE_PORT_REQUIRED', self.service.issue_turn, object(), 'k', r['native_sid'], 'POST', 'x', b'body')

    def test_exact_registry_and_v41_upgrade_no_existing_rows_changed(self):
        self.assertEqual(contracts.SCHEMA_VERSION, 42)
        self.assertEqual([v for v, _ in MIGRATIONS], list(range(1, 43)))
        db = self.root/'old41'
        from contextlib import closing
        with closing(sqlite3.connect(db)) as conn, conn:
            for v, path in MIGRATIONS:
                if v < 42:
                    for stmt in _split_sql_statements(path.read_text()):
                        conn.execute(stmt)
            conn.execute("INSERT INTO schema_meta VALUES ('schema_version','41')")
            conn.execute("INSERT INTO finance_documents VALUES ('legacy','r0')")
        with Store(db, self.root/'oldblobs') as st:
            self.assertEqual([tuple(x) for x in st.conn.execute('SELECT * FROM finance_documents')], [('legacy', 'r0')])
            self.assertEqual(st.conn.execute('SELECT count(*) FROM ui26_profile_routes').fetchone()[0], 0)
            self.assertEqual(st.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')


if __name__ == '__main__':
    unittest.main()
