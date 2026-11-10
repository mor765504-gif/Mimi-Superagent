"""Real App, C1 and Core with synthetic protocol events, never production data."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from assisthub_core.store import Store
from server.app import App, Request
from server.features.org_actual.feature import register
from server.shared.profiles_host import ProfilesHost
from server.shared.transport import ApiError
from deploy.mimi_cli.mimi_org_actual_features import build


class OrgMountTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.core = SimpleNamespace(store=self.store)
        self.scope = ('owner', 'default')
        self.auth = {'authenticated': True, 'principal': 'owner', 'profile': 'default'}
        self.current = dict(self.auth)
        self.profiles = ProfilesHost(self.core, selectors={self.scope:'owner-selector'}, identity_for=lambda _:self.current,
            scopes={self.scope:dict(bindings={'mimi':'default'}, config_revision='1', native_port=object(),
                                    clients={'default':object()}, issuer_id='test', issuer_key=b'x'*32)})
        self.now = datetime(2026, 10, 26, tzinfo=timezone.utc)
        self.registry = self.root/'seats.json'
        self.original = json.dumps({'seats': [
            {'id':'lead','name':'Lead','parent':None,'layer':'apex','status':'active'},
            {'id':'worker','name':'Worker','parent':None,'layer':'core','status':'active'}]}).encode()
        self.registry.write_bytes(self.original)
        self.events = self.root/'synthetic-observations.jsonl'
        rows = [dict(run_id='r', call_id=str(i), event_id='e'+str(i), occurred_at=(self.now-timedelta(days=1)).isoformat(),
                     caller_seat_id='lead', seat_id='worker') for i in range(5)]
        rows += [dict(run_id='old',call_id='old',occurred_at=(self.now-timedelta(days=31)).isoformat(),caller_seat_id='lead',seat_id='worker'),
                 dict(run_id='missing',call_id='missing',occurred_at=(self.now-timedelta(hours=1)).isoformat(),seat_id='worker'),
                 dict(run_id='untimed',call_id='untimed',caller_seat_id='lead',seat_id='worker'),
                 dict(run_id='active',seat='worker',started=(self.now-timedelta(minutes=1)).isoformat())]
        self.events.write_text(''.join(json.dumps(row)+'\n' for row in rows))
        self.config = dict(registry_path=self.registry, registry_source_id='trusted-registry',
                           observations_path=self.events, observation_source_id='synthetic-test', write_enabled=True, source_kind='fixture')

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def app(self, config):
        options = build(core_host=self.core, profile_host=self.profiles, scope=self.scope, config=config, clock=lambda:self.now)
        app = App(services=options['services'], fixture=True)
        app.set_auth_provider(lambda _:self.auth)
        register(app)
        return app

    def request(self, app, method, data=None):
        path = '/api/features/org_actual/' + ('snapshot' if method == 'GET' else 'decisions')
        return app.handle(Request(method,path,{}, {},json=data))[1]

    def test_real_protocol_and_decision_lifecycle(self):
        app = self.app(self.config)
        snap = self.request(app, 'GET')
        history = snap['history']
        self.assertEqual(history['counts'][0]['count'], 5)
        self.assertEqual(history['counts'][0]['evidence'][0]['evidence_ref'], 'synthetic-test:1')
        self.assertEqual(history['window_start'], (self.now-timedelta(days=30)).isoformat())
        self.assertEqual(history['coverage']['status'], 'unknown')
        self.assertEqual(len(history['excluded']), 1)
        self.assertEqual(history['diagnostics'][0]['reason'], 'missing_identity_or_time')
        self.assertEqual(history['unassigned'][0]['unassigned_reason'], 'caller_unknown')
        self.assertEqual(history['current']['runs'][0]['run_id'], 'active')
        self.assertEqual(len(snap['proposals']), 1)
        p = snap['proposals'][0]
        body = dict(proposal_id=p['proposal_id'], choice='accept', expected_version=p['revision'],
                    expected_registry_version=snap['registry_version'], request_key='accept-1')
        accepted = self.request(app, 'POST', body)
        self.assertEqual(json.loads(self.registry.read_text())['seats'][1]['called_via'], ['lead'])
        app = self.app(self.config)  # New port reads the same durable Core journal.
        self.assertEqual(self.request(app, 'GET')['decisions'][0]['state'], 'committed')
        self.assertEqual(self.request(app, 'POST', body)['receipt'], accepted['receipt'])
        bad = dict(body, choice='reject')
        with self.assertRaises(ApiError) as cm: self.request(app, 'POST', bad)
        self.assertEqual(cm.exception.code, 'REQUEST_KEY_CONFLICT')
        stale = dict(body, request_key='stale')
        with self.assertRaises(ApiError) as cm: self.request(app, 'POST', stale)
        self.assertEqual(cm.exception.code, 'VERSION_CONFLICT')
        undo = dict(body, choice='undo', expected_version=1, expected_registry_version=accepted['registry_version'], request_key='undo')
        accepted_raw = self.registry.read_bytes()
        changed = json.loads(accepted_raw); changed['external'] = True
        self.registry.write_text(json.dumps(changed))
        with self.assertRaises(ApiError) as cm: self.request(app, 'POST', undo)
        self.assertEqual(cm.exception.code, 'VERSION_CONFLICT')
        self.assertTrue(json.loads(self.registry.read_text())['external'])
        self.registry.write_bytes(accepted_raw)
        undone = self.request(app, 'POST', undo)
        self.assertEqual(self.registry.read_bytes(), self.original)
        self.assertEqual(undone['receipt']['correction_of'], accepted['receipt']['decision_ref'])
        self.assertEqual(len(self.request(app, 'GET')['decisions']), 2)
        self.current = {'authenticated':False, 'principal':'owner', 'profile':'default'}
        with self.assertRaises(ApiError): self.request(app, 'GET')
        with self.assertRaises(ApiError): self.request(app, 'POST', body)
        self.current = {'authenticated':True, 'principal':'owner', 'profile':'other'}
        with self.assertRaises(ApiError): self.request(app, 'GET')

    def test_unconfigured_readonly_and_same_store(self):
        before = {p.name for p in self.root.iterdir()}
        build(core_host=self.core, profile_host=self.profiles, scope=self.scope, config=self.config)
        self.assertEqual(before, {p.name for p in self.root.iterdir()})
        for config, code in [(None, 'ORG_ACTUAL_NOT_CONFIGURED'), (dict(self.config, write_enabled=False), 'ORG_ACTUAL_READONLY')]:
            with self.assertRaises(ApiError) as cm: self.request(self.app(config), 'GET')
            self.assertEqual(cm.exception.code, code)
        with self.assertRaisesRegex(ValueError, 'org_core_store_mismatch'):
            build(core_host=SimpleNamespace(store=object()), profile_host=self.profiles, scope=self.scope)

if __name__ == '__main__': unittest.main()
