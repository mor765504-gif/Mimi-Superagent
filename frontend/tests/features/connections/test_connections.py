"""Real Core Store/adapters. Remote APIs and native gateway are external fixtures."""
import asyncio
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[3]
# Explicit legacy overrides remain supported; paired source is the default.
BACKEND = Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend' if (ROOT.parent/'backend/core').is_dir() else ROOT/'.local/backend')).resolve()
sys.path[:0] = [str(BACKEND), str(BACKEND / 'core')]
from assisthub_core.store import Store
from adapters.gcal_projection.google import CalendarClient, GoogleApi
from adapters.ui26_connections import (
    BilibiliSource, CalendarSource, ConnectionError, GmailSource, SOURCE_IDS,
    SystemdUnit, WecomSource, ZoteroSource,
)
from deploy.mimi_cli.ui26_connections import compose

NOW = datetime(2026, 10, 26, tzinfo=timezone.utc)
IDENTITY = dict(authenticated=True, principal='alice', profile='private',
                allowed_sessions=['s-1'], allowed_seats=['mimi'])
SCOPE = ('alice', 'private')

class NativeAdapterFixture:
    _bot_id = 'bot-test'
    is_connected = False
    starts = 0
    stops = 0
    async def connect(self):
        self.starts += 1
        self.is_connected = True
    async def disconnect(self):
        self.stops += 1
        self.is_connected = False

class ExternalGoogleFixture:
    def __init__(self):
        self.calls, self.gmail_status, self.calendar_status = [], 200, 200
        self.account, self.role = 'test@example.invalid', 'reader'
    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url))
        if 'oauth2.googleapis.com/token' in url:
            return 200, json.dumps(dict(access_token='fixture-secret', expires_in=3600)).encode()
        if 'gmail.googleapis.com' in url:
            status = self.gmail_status
            data = dict(emailAddress=self.account) if url.endswith('/profile') else {'messages': []}
        else:
            status = self.calendar_status
            if url.endswith('/calendarList/primary'):
                data = dict(id=self.account, accessRole='owner')
            elif '/calendarList/' in url:
                data = dict(id='test-calendar', accessRole=self.role)
            else:
                data = dict(items=[])
        if status != 200:
            data = {'error': {'message': 'denied'}}
        return status, json.dumps(data).encode()

class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='u07-core-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.store = Store(self.path / 'core.db', self.path / 'blobs')
        self.addCleanup(self.store.close)
        # Store owns its migrations, including connection tables. Never reapply
        # the historical standalone SQL on a current migrated Store.
        self.zotero = self.path / 'zotero.sqlite'
        with sqlite3.connect(self.zotero) as db:
            db.executescript('CREATE TABLE libraries(libraryID INTEGER PRIMARY KEY); '
                'CREATE TABLE items(itemID INTEGER, libraryID INTEGER); '
                'INSERT INTO libraries VALUES(1); INSERT INTO items VALUES(17,1);')
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_loop)
        self.native, self.google = NativeAdapterFixture(), ExternalGoogleFixture()
        credentials = dict(client_id='fixture', client_secret='fixture', refresh_token='fixture')
        self.bili_http = Mock(return_value=(200, dict(code=0, data=dict(isLogin=True, mid=42))))
        self.job_active = False
        def job_command(argv, **kwargs):
            if argv[1] in ('start', 'stop'):
                self.job_active = argv[1] == 'start'
            return SimpleNamespace(returncode=0, stdout='LoadState=loaded\nActiveState=' +
                                   ('active' if self.job_active else 'inactive'))
        bili_job = SystemdUnit('ui26-fixture-bili.service', run=job_command)
        self.sources = {
            'wecom': WecomSource('private', 'bot-test', self.native, self.loop),
            'zotero': ZoteroSource(self.zotero, 1),
            'bilibili': BilibiliSource(lambda: 'SESSDATA=fixture', 42, lifecycle=bili_job, http=self.bili_http),
            'gmail': GmailSource(GoogleApi(credentials, http=self.google), 'test@example.invalid'),
            'calendar': CalendarSource(CalendarClient(credentials, 'test-calendar', http=self.google),
                                       'test@example.invalid'),
        }
        self.grants = {SCOPE: {source: {'read', 'connect', 'disconnect'} for source in SOURCE_IDS}}
        self.service = compose(self.store, sources={SCOPE: self.sources}, grants=self.grants, clock=lambda: NOW)
    def stop_loop(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=3)
        self.loop.close()
    def action(self, source, operation='connect', key=None, version=None, identity=None):
        if version is None:
            version = next(row['version'] for row in self.service.list(identity or IDENTITY)['sources'] if row['source'] == source)
        return self.service.action(identity or IDENTITY, dict(source=source, operation=operation,
            request_key=key or source + '-' + operation, expected_version=version))
    def test_five_sources_bind_readback_and_disable(self):
        self.assertEqual(set(SOURCE_IDS), set(self.sources))
        self.grants[SCOPE]['wecom'].add('receive')
        for source in SOURCE_IDS:
            with self.subTest(source=source):
                bound = self.action(source)
                self.assertEqual(bound['status'], 'PASS', bound)
                status = bound['current']
                for field in ('configured', 'healthy', 'enabled', 'full_ready', 'executable', 'bound'):
                    self.assertIs(status[field], True, (source, field, status))
                permission = 'receive' if source == 'wecom' else 'read'
                runtime, readback = self.service.read_binding(IDENTITY, source, permission=permission, session_id='s-1')
                self.assertIs(runtime, self.sources[source])
                self.assertEqual(readback['binding_target'], status['observed_target'])
                disabled = self.action(source, 'disconnect')
                self.assertEqual(disabled['status'], 'PASS', disabled)
                self.assertFalse(disabled['current']['enabled'])
                self.assertFalse(disabled['current']['full_ready'])
                self.assertFalse(disabled['third_party_authorization_revoked'])
                with self.assertRaises(ConnectionError):
                    self.service.read_binding(IDENTITY, source, permission=permission)
        self.assertEqual(self.native.starts, 1)
        self.assertEqual(self.native.stops, 1)
        self.assertEqual(self.bili_http.call_args.args[1], 'https://api.bilibili.com/x/web-interface/nav')
        self.assertTrue(all(method == 'GET' for method, url in self.google.calls if '/token' not in url))
        with sqlite3.connect(self.zotero) as db:
            self.assertEqual(db.execute('SELECT * FROM items').fetchall(), [(17, 1)])
    def test_consumer_permission_requires_current_host_grant(self):
        status = self.action('wecom')['current']
        self.assertTrue(status['full_ready'])
        self.assertIn('receive', status['permissions'])
        self.assertNotIn('receive', self.grants[SCOPE]['wecom'])
        with self.assertRaisesRegex(ConnectionError, '^source_permission_denied$') as error:
            self.service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='s-1')
        self.assertEqual(error.exception.status, 403)
    def test_consumer_explicit_grant_and_revoked_grant_replay(self):
        self.grants[SCOPE]['wecom'].add('receive')
        self.assertEqual(self.action('wecom', key='consumer-connect', version=0)['status'], 'PASS')
        runtime, status = self.service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='s-1')
        self.assertIs(runtime, self.sources['wecom'])
        self.assertTrue(status['full_ready'])
        with self.assertRaisesRegex(ConnectionError, '^authentication_required$'):
            self.service.read_binding(dict(IDENTITY, authenticated=False), 'wecom', permission='receive', session_id='s-1')
        for override in (dict(principal='mallory'), dict(profile='office')):
            with self.subTest(override=override):
                with self.assertRaisesRegex(ConnectionError, '^source_permission_denied$'):
                    self.service.read_binding(dict(IDENTITY, **override), 'wecom', permission='receive', session_id='s-1')
        with self.assertRaisesRegex(ConnectionError, '^session_permission_denied$'):
            self.service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='private-other')
        self.native.is_connected = False
        with self.assertRaisesRegex(ConnectionError, '^wecom_bot_disconnected$'):
            self.service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='s-1')
        self.native.is_connected = True
        self.grants[SCOPE]['wecom'].remove('receive')
        self.service = compose(self.store, sources={SCOPE: self.sources}, grants=self.grants, clock=lambda: NOW)
        replay = self.action('wecom', key='consumer-connect', version=0)
        self.assertTrue(replay['replayed'])
        self.assertTrue(replay['current']['full_ready'])
        self.assertIn('receive', replay['current']['permissions'])
        with self.assertRaisesRegex(ConnectionError, '^source_permission_denied$') as error:
            self.service.read_binding(IDENTITY, 'wecom', permission='receive', session_id='s-1')
        self.assertEqual(error.exception.status, 403)
        self.assertEqual(self.native.starts, 1)
    def test_google_authorizations_separate_and_failure_persisted(self):
        self.google.gmail_status = 403
        failed = self.action('gmail')
        self.assertEqual(failed['status'], 'FAIL')
        self.assertEqual(failed['reason'], 'provider_http_403')
        status = {s['source']: s for s in self.service.list(IDENTITY)['sources']}
        self.assertTrue(status['gmail']['configured'])
        self.assertFalse(status['gmail']['healthy'])
        self.assertFalse(status['gmail']['enabled'])
        self.assertEqual(status['gmail']['last_action_error'], 'provider_http_403')
        self.assertEqual(self.action('calendar')['status'], 'PASS')
        self.google.gmail_status = 200
        self.assertEqual(self.action('gmail', key='gmail-fixed')['status'], 'PASS')
        self.assertIsNone(next(s for s in self.service.list(IDENTITY)['sources'] if s['source'] == 'gmail')['last_action_error'])
    def test_idempotency_restart_and_latest_grants(self):
        first = self.action('wecom', key='request-1', version=0)
        self.service = compose(self.store, sources={SCOPE: self.sources}, grants=self.grants, clock=lambda: NOW)
        replay = self.action('wecom', key='request-1', version=0)
        self.assertTrue(replay['replayed'])
        self.assertEqual(first['current']['version'], replay['current']['version'])
        self.assertEqual(self.native.starts, 1)
        with self.assertRaisesRegex(ConnectionError, 'request_key_conflict'):
            self.action('wecom', 'disconnect', key='request-1', version=0)
        with self.assertRaisesRegex(ConnectionError, 'source_version_conflict'):
            self.action('wecom', key='request-2', version=0)
        self.grants[SCOPE]['wecom'].remove('connect')
        with self.assertRaisesRegex(ConnectionError, 'source_permission_denied'):
            self.action('wecom', key='request-1', version=0)
    def test_pending_external_effect_not_repeated(self):
        payload = dict(source='wecom', operation='connect', request_key='crash-1', expected_version=0)
        import hashlib
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        self.store.conn.execute('INSERT INTO ui26_source_requests VALUES(?,?,?,?,?,?)',
                               (*SCOPE, 'crash-1', fingerprint, 'pending', None))
        with self.assertRaisesRegex(ConnectionError, 'action_outcome_unknown'):
            self.service.action(IDENTITY, payload)
        self.assertEqual(self.native.starts, 0)
    def test_identity_payload_and_session_not_authority(self):
        payload = dict(source='zotero', operation='connect', request_key='x', expected_version=0, principal='mallory')
        with self.assertRaisesRegex(ConnectionError, 'action_fields_invalid'):
            self.service.action(IDENTITY, payload)
        for override in (dict(principal='mallory'), dict(profile='office')):
            with self.assertRaisesRegex(ConnectionError, 'source_permission_denied'):
                self.action('zotero', identity=dict(IDENTITY, **override), version=0)
        with self.assertRaisesRegex(ConnectionError, 'authentication_required'):
            self.service.list(dict(IDENTITY, authenticated=False))
        self.action('zotero')
        with self.assertRaisesRegex(ConnectionError, 'session_permission_denied'):
            self.service.read_binding(IDENTITY, 'zotero', session_id='private-other')
    def test_targets_and_permissions_from_actual_provider(self):
        self.google.account = 'other@example.invalid'
        for source in ('gmail', 'calendar'):
            self.assertEqual(self.action(source)['status'], 'FAIL')
        self.google.account = 'test@example.invalid'
        self.action('calendar', key='correct-account')
        self.grants[SCOPE]['calendar'].add('calendar.write')
        with self.assertRaisesRegex(ConnectionError, '^source_not_executable$'):
            self.service.read_binding(IDENTITY, 'calendar', permission='calendar.write')
        self.bili_http.return_value = 200, dict(code=0, data=dict(isLogin=True, mid=99))
        self.assertEqual(self.action('bilibili')['reason'], 'bilibili_account_mismatch')
    def test_stale_observation_never_green(self):
        source = self.sources['zotero']
        original = source.observe
        source.observe = lambda: dict(original(), observed_at=(NOW - timedelta(seconds=301)).isoformat())
        receipt = self.action('zotero')
        self.assertEqual(receipt['status'], 'FAIL')
        self.assertFalse(receipt['current']['healthy'])
        self.assertFalse(receipt['current']['full_ready'])
        self.assertEqual(receipt['current']['reason'], 'observation_stale_or_missing')
    def test_credentials_missing_or_native_bot_failure(self):
        self.sources['bilibili'].cookie_reader = lambda: ''
        self.assertEqual(self.action('bilibili')['reason'], 'bilibili_credentials_missing')
        self.native._bot_id = 'wrong-bot'
        self.assertEqual(self.action('wecom')['reason'], 'wecom_bot_binding_mismatch')
    def test_bili_missing_job_is_not_ready(self):
        self.sources['bilibili'].lifecycle = None
        result = self.action('bilibili')
        self.assertEqual(result['status'], 'FAIL')
        self.assertEqual(result['reason'], 'bilibili_job_control_missing')
        self.assertFalse(result['current']['full_ready'])
        self.assertFalse(result['current']['enabled'])
    def test_library_unreadable_and_empty_library(self):
        self.sources['zotero'].library_id = 2
        self.assertEqual(self.action('zotero')['reason'], 'zotero_library_not_found')
        with sqlite3.connect(self.zotero) as db:
            db.execute('INSERT INTO libraries VALUES(2)')
        self.assertEqual(self.action('zotero', key='library-now-exists')['status'], 'PASS')
    def test_provider_secret_never_in_receipt(self):
        self.sources['bilibili'].cookie_reader = Mock(side_effect=RuntimeError('SESSDATA=private-secret'))
        result = self.action('bilibili')
        self.assertEqual(result['status'], 'FAIL')
        self.assertNotIn('private-secret', json.dumps(result))
    def test_host_stop_readback_and_scoped_unit(self):
        active = {'value': False}
        def command(argv, **kwargs):
            op = argv[1]
            if op in ('start', 'stop'):
                active['value'] = op == 'start'
            return SimpleNamespace(returncode=0, stdout='LoadState=loaded\nActiveState=' + ('active' if active['value'] else 'inactive'))
        self.sources['bilibili'].lifecycle = SystemdUnit('ui26-test-bili.service', run=command)
        self.assertEqual(self.action('bilibili')['effect_scope'], 'dedicated_host_unit')
        self.assertTrue(active['value'])
        self.assertEqual(self.action('bilibili', 'disconnect')['status'], 'PASS')
        self.assertFalse(active['value'])
        self.sources['gmail'].lifecycle = SystemdUnit('ui26-test-bili.service', run=command)
        with self.assertRaisesRegex(ValueError, 'host_unit_must_be_source_dedicated'):
            compose(self.store, sources={SCOPE: self.sources}, grants=self.grants)
    def test_failed_stop_preserves_binding_and_error(self):
        self.action('bilibili')
        self.sources['bilibili'].activate = Mock(side_effect=ConnectionError('host_stop_denied', 403))
        result = self.action('bilibili', 'disconnect')
        self.assertEqual(result['status'], 'FAIL')
        self.assertTrue(result['current']['enabled'])
        self.assertEqual(result['reason'], 'host_stop_denied')
        row = next(s for s in self.service.list(IDENTITY)['sources'] if s['source'] == 'bilibili')
        self.assertEqual(row['last_action_error'], 'host_stop_denied')
    def test_real_I0_application_boundary_and_ipc_adapter(self):
        i0 = Path(os.environ.get('UI26_I0_ROOT', ROOT if (ROOT/'server/app.py').is_file() else ROOT.parent/'I0')).resolve()
        sys.path.insert(0, str(i0))
        from server.app import App, Request
        from server.shared.transport import ApiError
        from deploy.mimi_cli.ui26_connections import ConnectionHost
        spec = importlib.util.spec_from_file_location('connection_ipc', ROOT / 'server/features/connections/core_client.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        host = ConnectionHost(self.service, {'selector-opaque': IDENTITY})
        class ClientFixture:
            def call(_self, op, args):
                self.assertEqual(op, 'ui26_connections')
                self.assertNotIn('principal', args)
                return host.call(args, privileged=True)
        bridge = module.CoreConnections(ClientFixture(), {SCOPE: 'selector-opaque'})
        spec = importlib.util.spec_from_file_location('connections_feature', ROOT / 'server/features/connections/feature.py')
        feature = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(feature)
        app = App(root=ROOT, services={'connections': bridge, 'connections_auth': lambda request: IDENTITY})
        feature.register(app)
        request = Request('GET', '/api/features/connections/sources', {}, {'X-Owner': 'mallory'})
        status, listing = app.handle(request)
        self.assertEqual(status, 200)
        self.assertEqual(listing['identity']['principal'], 'alice')
        self.assertEqual(len(listing['sources']), 5)
        request = Request('POST', '/api/features/connections/action', {}, {},
            dict(source='zotero', operation='connect', request_key='route-1', expected_version=0))
        self.assertEqual(app.handle(request)[1]['status'], 'PASS')
        for preset, sample in [('cn', 'tencent_docs'), ('global', 'github')]:
            _, catalog = app.handle(Request('GET', '/api/features/capabilities/catalog',
                                            {'preset': [preset]}, {}))
            entry = next(row for row in catalog['entries'] if row['id'] == sample)
            self.assertEqual(entry['availability'], 'UNVERIFIED')
            status, result = app.handle(Request('POST', '/api/features/capabilities/auth/resume',
                                                {}, {}, {'provider_id': sample}))
            self.assertEqual(status, 200)
            self.assertEqual(result['connection'], entry['connection'])
            self.assertEqual(result['connection']['reason'], 'provider_readback_unavailable')
            self.assertFalse(result['official_mcp_verified'])
            self.assertIsNone(result['connection']['receipt_ref'])
        _, zotero = app.handle(Request('POST', '/api/features/capabilities/auth/resume',
                                       {}, {}, {'provider_id': 'zotero'}))
        self.assertEqual(zotero['connection']['state'], 'AUTHORIZED')
        self.assertFalse(zotero['official_mcp_verified'])
        for path, method, query, body, expected in [
            ('catalog', 'GET', {'preset': ['unknown']}, None, 400),
            ('auth/resume', 'POST', {}, {'provider_id': 'unlisted'}, 404),
            ('auth/resume', 'POST', {}, {'provider_id': 'github', 'principal': 'other'}, 400),
        ]:
            with self.assertRaises(ApiError) as invalid:
                app.handle(Request(method, '/api/features/capabilities/' + path, query, {}, body))
            self.assertEqual(invalid.exception.status, expected)
        request.json = dict(request.json, principal='other')
        with self.assertRaisesRegex(ApiError, 'action_fields_invalid'):
            app.handle(request)
        self.google.gmail_status = 403
        request.json = dict(source='gmail', operation='connect', request_key='gmail-route', expected_version=0)
        with self.assertRaises(ApiError) as error:
            app.handle(request)
        self.assertEqual(error.exception.payload()['error']['details']['reason'], 'provider_http_403')
        app.auth_provider = None
        with self.assertRaises(ApiError) as error:
            app.handle(request)
        self.assertEqual(error.exception.status, 401)
        self.assertEqual(host.call({'selector':'selector-opaque','operation':'list','args':{}}, privileged=False)
                         ['connection_error']['code'], 'host_channel_required')


if __name__ == '__main__':
    unittest.main()
