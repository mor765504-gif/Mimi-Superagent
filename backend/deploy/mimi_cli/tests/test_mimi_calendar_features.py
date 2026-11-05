import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlparse

from adapters.gcal_projection.auth import SCOPE
from adapters.gcal_projection.cli import credential_fingerprint
from adapters.gcal_projection.google import CalendarClient
from assisthub_core import store
from assisthub_core.tools.registry import ToolContext
from assisthub_core.tools.authority import HostAuthority, HostIdentity, GuardedWriter
from deploy.mimi_cli.mimi_calendar_features import build
from server.app import App, Request
from server.features.mimi_today_brief.adapter import BoundCoreTools
from server.features.mimi_today_brief.feature import BASE, register
from server.shared.transport import ApiError

NOW = datetime(2026, 10, 25, 23, 30, tzinfo=timezone.utc)
IDENTITY = {'authenticated': True, 'principal': 'test-owner', 'profile': 'test-profile'}
SCOPE_KEY = ('test-owner', 'test-profile')


class Protocol:
    def __init__(self):
        self.events = {}
        self.writes = 0
        self.gets = 0
        self.unknown = False
        self.conflict = False

    def http(self, method, url, headers, body, timeout):
        if 'oauth2.googleapis.com/token' in url:
            return 200, b'{"access_token":"synthetic","expires_in":3600}'
        path = unquote(urlparse(url).path)
        if method == 'POST':
            event = json.loads(body)
            self.writes += 1
            event['etag'] = '"v1"'
            self.events[event['id']] = event
            if self.unknown:
                self.unknown = False
                from adapters.gcal_projection.google import GoogleUnknown
                raise GoogleUnknown('synthetic lost response')
            return 200, json.dumps(event).encode()
        event_id = path.rsplit('/', 1)[-1]
        if method == 'GET':
            self.gets += 1
            return (200, json.dumps(self.events[event_id]).encode()) if event_id in self.events else (404, b'{}')
        if method == 'PUT':
            self.writes += 1
            if self.conflict:
                return 412, b'{}'
            raise AssertionError('unexpected update')
        raise AssertionError(method)


class CalendarHostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.state_dir = root / 'state'
        self.state_dir.mkdir()
        self.credentials = root / 'credentials.json'
        self.metadata = root / 'identity.json'
        self.config = root / 'config.json'
        self.creds = {'client_id': 'synthetic', 'client_secret': 'synthetic', 'refresh_token': 'synthetic', 'scopes': [SCOPE]}
        self.write(self.credentials, self.creds)
        self.binding = {'host_ref': 'synthetic-host', 'account_ref': 'synthetic-account', 'calendar_id': 'synthetic-calendar'}
        self.write(self.metadata, {'version': 1, 'binding': self.binding, 'credentials_path': str(self.credentials),
                                  'credentials_sha256': credential_fingerprint(CalendarClient(self.creds, 'synthetic-calendar'))})
        self.write(self.config, {'version': 1, 'credentials_path': str(self.credentials), 'identity_path': str(self.metadata),
                                 'state_path': str(self.state_dir / 'sidecar.json'), 'calendar_id': 'synthetic-calendar'})
        self.current = dict(IDENTITY)
        self.protocol = Protocol()
        self.store = store.Store(root / 'core.db', root / 'blobs')
        self.authority = HostAuthority()
        host_identity = HostIdentity(*SCOPE_KEY, 'synthetic-account', SCOPE_KEY[1], 1)
        self.ref = self.authority.register(current=lambda: host_identity, permits=lambda *args: True)
        ref = self.ref
        self.core = BoundCoreTools({SCOPE_KEY: ToolContext(lambda: store.open_reader(self.store.db_path), {},
            now=lambda: NOW, command=GuardedWriter(self.store, self.authority, ref),
            authority=self.authority, binding_ref=ref, owner_ref=SCOPE_KEY[0], scope=SCOPE_KEY[1])})
        self.client_patch = patch('adapters.gcal_projection.google.CalendarClient',
            side_effect=lambda credentials, target: CalendarClient(credentials, target, http=self.protocol.http))
        self.client_patch.start()
        services = build(lambda selector: self.current, selector='owner', scope=SCOPE_KEY, authority=self.authority, binding_ref=self.ref,
                         config_path=self.config, clock=lambda: NOW)
        services['ui26.core_tools'] = self.core
        self.app = App(root=root, services=services)
        self.app.set_auth_provider(lambda request: IDENTITY)
        register(self.app)

    def tearDown(self):
        self.client_patch.stop()
        self.store.close()
        self.tmp.cleanup()

    @staticmethod
    def write(path, data):
        path.write_text(json.dumps(data))
        path.chmod(0o600)

    def req(self, suffix, method='GET', body=None):
        return self.app.handle(Request(method, BASE + suffix, {}, {}, body))[1]

    def record(self):
        return self.req('/schedule/record_event', 'POST', {'title': 'synthetic meeting',
            'starts_at': '2026-10-26T09:00:00+08:00', 'ends_at': '2026-10-26T10:00:00+08:00',
            'request_key': 'same-request'})['data']

    def test_app_core_and_projection_idempotency_conflict_and_revocation(self):
        event = self.record()['event']
        self.assertEqual(self.record()['reason'], 'already_recorded')
        overlap = self.req('/schedule/record_event', 'POST', {'title': 'overlap',
            'starts_at': '2026-10-26T09:00:00+08:00', 'ends_at': '2026-10-26T10:00:00+08:00',
            'request_key': 'other'})['data']
        self.assertEqual(overlap['conflicts'][0]['event_id'], event['event_id'])
        self.req('/schedule/cancel_event', 'POST', {'event_id': overlap['event']['event_id']})
        self.assertEqual(self.req('/schedule/confirm_event', 'POST', {'event_id': event['event_id'],
                            'expected_version': 999})['data']['reason'], 'version_conflict')
        self.assertEqual(self.req('/schedule')['data']['commitments'][0]['event_id'], event['event_id'])
        self.assertEqual(self.req('/calendar/reconcile', 'POST', {})['created'], 1)
        self.assertEqual(self.req('/calendar/reconcile', 'POST', {})['unchanged'], 1)
        self.assertEqual(self.protocol.writes, 1)
        self.assertIn('event:' + event['event_id'], self.req('/calendar')['events'])
        self.store.conn.execute('UPDATE events SET title=? WHERE event_id=?', ('changed', event['event_id']))
        self.store.conn.commit()
        self.protocol.conflict = True
        result = self.req('/calendar/reconcile', 'POST', {})
        self.assertEqual(result['drift'][0]['kind'], 'etag_changed_during_write')
        self.current = {**IDENTITY, 'authenticated': False}
        with self.assertRaises(ApiError) as error:
            self.req('/calendar/reconcile', 'POST', {})
        self.assertEqual(error.exception.status, 403)
        self.assertEqual(self.protocol.writes, 2)

    def test_unknown_effect_is_read_back_and_quarantined(self):
        self.record()
        self.protocol.unknown = True
        self.assertEqual(len(self.req('/calendar/reconcile', 'POST', {})['unknown']), 1)
        before = self.protocol.gets
        result = self.req('/calendar/reconcile', 'POST', {})
        self.assertGreater(self.protocol.gets, before)
        self.assertTrue(result['recovery']['coverage']['complete'])
        self.assertEqual(result['recovery']['status'], 'quarantined')
        self.assertEqual(self.protocol.writes, 1)

    def test_missing_and_changed_host_configuration(self):
        services = build(lambda _: IDENTITY, selector='owner', scope=SCOPE_KEY, authority=self.authority, binding_ref=self.ref, config_path=None)
        self.assertEqual(services, {})
        services['ui26.core_tools'] = self.core
        unconfigured = App(root=Path(self.tmp.name), services=services)
        unconfigured.set_auth_provider(lambda request: IDENTITY)
        register(unconfigured)
        with self.assertRaises(ApiError) as missing:
            unconfigured.handle(Request('GET', BASE + '/calendar', {}, {}, None))
        self.assertEqual(missing.exception.code, 'CALENDAR_UNAVAILABLE')
        self.write(self.config, {'version': 1, 'calendar_id': ''})
        self.assertEqual(build(lambda _: IDENTITY, selector='owner', scope=SCOPE_KEY, authority=self.authority, binding_ref=self.ref, config_path=self.config), {})
        with self.assertRaises(ApiError) as error:
            self.req('/calendar')
        self.assertEqual(error.exception.code, 'CALENDAR_UNAVAILABLE')
        self.assertEqual(self.protocol.writes, 0)

    def test_revocation_during_recovery_stops_write(self):
        self.record()
        original = self.protocol.http
        def revoke_after_get(method, url, headers, body, timeout):
            result = original(method, url, headers, body, timeout)
            if method == 'GET':
                self.current = {**IDENTITY, 'authenticated': False}
            return result
        self.protocol.http = revoke_after_get
        with self.assertRaises(ApiError):
            self.req('/calendar/reconcile', 'POST', {})
        self.assertEqual(self.protocol.writes, 0)

    def test_core_authority_revocation_denies_read_and_write(self):
        self.record()
        self.req('/calendar/reconcile', 'POST', {})
        self.authority.revoke(self.ref)
        for suffix, method in [('/calendar', 'GET'), ('/calendar/reconcile', 'POST')]:
            with self.assertRaises(ApiError) as error:
                self.req(suffix, method, {} if method == 'POST' else None)
            self.assertIn(error.exception.status, (403, 503))
        self.assertEqual(self.protocol.writes, 1)

    def test_provider_authorization_rejected_has_no_effect(self):
        self.record()
        original = self.protocol.http
        def denied(method, url, headers, body, timeout):
            if 'oauth2.googleapis.com/token' in url:
                return 400, b'{"error":"invalid_grant"}'
            return original(method, url, headers, body, timeout)
        self.protocol.http = denied
        result = self.req('/calendar/reconcile', 'POST', {})
        self.assertFalse(result['recovery']['coverage']['complete'])
        self.assertEqual(self.protocol.writes, 0)

    def test_host_account_or_credential_change_rejected(self):
        self.record()
        self.req('/calendar/reconcile', 'POST', {})
        self.write(self.metadata, {'version': 1, 'binding': {**self.binding, 'account_ref': 'other'},
                                   'credentials_path': str(self.credentials),
                                   'credentials_sha256': credential_fingerprint(CalendarClient(self.creds, 'synthetic-calendar'))})
        with self.assertRaises(ApiError):
            self.req('/calendar/reconcile', 'POST', {})
        self.assertEqual(self.protocol.writes, 1)
        self.write(self.credentials, {**self.creds, 'scopes': []})
        with self.assertRaises(ApiError):
            self.req('/calendar')
        self.assertEqual(self.protocol.writes, 1)
