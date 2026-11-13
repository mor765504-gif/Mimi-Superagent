"""Controlled protocol through the actual personal App/Core U07 boundary."""
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from assisthub_core.server import CoreServer
from deploy.mimi_cli.mimi_connection_config import load, prepare
from deploy.mimi_cli.mimi_personal_features import build
from server.app import create_server
from server.shared.ui26_host import create_application

ROOT = Path(__file__).resolve().parents[4] / 'frontend'
SCOPE = ('owner', 'default')


class ConfigTests(unittest.TestCase):
    def test_empty_missing_validation_and_transport_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            self.assertEqual(load(p/'missing'), {})
            self.assertEqual(prepare({})[0], {})
            missing = {'gmail': {'config': {'credentials_path': str(p/'missing'), 'account_ref': 'a@example.test'}, 'grants': ['read', 'connect']}}
            self.assertEqual(prepare(missing)[0], {})
            for bad in ({'bilibili': {}}, {'gmail': {'config': {}, 'grants': ['read']}},
                        {'zotero': {'config': {'path': 'relative', 'library_id': 1}, 'grants': ['read']}}):
                with self.assertRaises(ValueError): prepare(bad)
            (p/'bad').write_text('{')
            with self.assertRaises(ValueError) as error: load(p/'bad')
            self.assertNotIn(str(p), str(error.exception))
            creds = p/'creds'; creds.write_text(json.dumps({'type':'authorized_user', 'client_id':'x', 'client_secret':'x', 'refresh_token':'x'}))
            missing['gmail']['config']['credentials_path'] = str(creds)
            sources, cleanup = prepare(missing)
            from adapters.gcal_projection.google import urllib_http
            self.assertIs(sources['gmail']['config']['api']._http, urllib_http)
            cleanup(); cleanup()
            creds.write_text('{')
            with self.assertRaises(ValueError) as error: prepare(missing)
            self.assertNotIn(str(p), str(error.exception))

    def test_http_google_zotero_and_revocation(self):
        with tempfile.TemporaryDirectory(prefix='cc-', dir='/tmp') as tmp:
            root = Path(tmp)
            creds = root/'creds.json'
            creds.write_text(json.dumps(dict(type='authorized_user', client_id='fixture', client_secret='fixture', refresh_token='fixture')))
            library = root/'z.sqlite'
            with sqlite3.connect(library) as db:
                db.executescript('CREATE TABLE libraries(libraryID INTEGER); CREATE TABLE items(itemID INTEGER, libraryID INTEGER); INSERT INTO libraries VALUES(7);')
            grants = ['read', 'connect', 'disconnect']
            data = {'gmail': {'config': {'credentials_path': str(creds), 'account_ref': 'a@example.test'}, 'grants': grants},
                    'calendar': {'config': {'credentials_path': str(creds), 'account_ref': 'a@example.test', 'calendar_id': 'target@example.test'}, 'grants': grants},
                    'zotero': {'config': {'path': str(library), 'library_id': 7}, 'grants': grants}}
            path = root/'sources.json'; path.write_text(json.dumps(data))
            state = {'expired': False, 'active': True, 'calls': []}
            def http(method, url, headers, body, timeout):
                state['calls'].append((method, url))
                if 'oauth2.googleapis.com/token' in url:
                    return 200, b'{"access_token":"fixture","expires_in":3600}'
                if state['expired']:
                    return 403, b'{"error":{"message":"expired"}}'
                if '/gmail/' in url:
                    return 200, json.dumps({'emailAddress': 'a@example.test'} if url.endswith('/profile') else {}).encode()
                if '/calendarList/primary' in url:
                    return 200, b'{"id":"a@example.test"}'
                if '/calendarList/' in url:
                    return 200, b'{"id":"target@example.test","accessRole":"reader"}'
                if '/events' in url:
                    return 200, b'{}'
                raise AssertionError('unexpected fixture request')
            sources, cleanup = prepare(load(path), http=http)
            self.assertEqual(state['calls'], [])
            def identity(selector):
                return dict(authenticated=True, principal='owner', profile='default') if state['active'] and selector == 'live-owner' else None
            options, personal_cleanup = build(identity, profile={}, timezone='UTC', sources=sources)
            core = CoreServer(root/'core.db', root/'blobs', root/'core.sock', host_socket_path=root/'host.sock')
            core.start()
            app = create_application(core.services, root=ROOT, identity_for=identity, verify_session=lambda request: 'live-owner', native_for=lambda _: None, selectors={SCOPE:'live-owner'}, **options)
            server = create_server(app, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            def request(path, payload=None):
                data = json.dumps(payload).encode() if payload is not None else None
                req = Request('http://127.0.0.1:%d%s' % (server.server_port, path), data=data, headers={'Content-Type':'application/json'} if data else {})
                try: response = urlopen(req, timeout=10)
                except HTTPError as exc: response = exc
                with response: return response.status, json.loads(response.read())
            def rows():
                status, data = request('/api/features/connections/sources')
                self.assertEqual(status, 200)
                return {item['source']: item for item in data['sources']}
            def action(source, operation, key, version):
                return request('/api/features/connections/action', dict(source=source, operation=operation, request_key=key, expected_version=version))
            try:
                initial = rows()
                for name in ('gmail','calendar','zotero'):
                    self.assertTrue(initial[name]['healthy']); self.assertFalse(initial[name]['full_ready'])
                    status, result = action(name, 'connect', name+'-connect', 0)
                    self.assertEqual(status, 200); self.assertTrue(result['current']['full_ready'])
                self.assertEqual(initial['bilibili']['reason'], 'source_configuration_missing')
                self.assertEqual(initial['wecom']['reason'], 'source_configuration_missing')
                self.assertEqual(action('wecom', 'connect', 'no-grant', 0)[0], 403)
                self.assertEqual(action('zotero', 'disconnect', 'zotero-off', 1)[0], 200)
                self.assertFalse(rows()['zotero']['full_ready'])
                self.assertEqual(action('gmail', 'disconnect', 'stale', 0)[0], 409)
                self.assertTrue(rows()['gmail']['full_ready'])
                state['expired'] = True
                expired = rows()
                for name in ('gmail', 'calendar'):
                    self.assertFalse(expired[name]['healthy']); self.assertFalse(expired[name]['authorized'])
                    self.assertFalse(expired[name]['full_ready']); self.assertEqual(expired[name]['reason'], 'provider_http_403')
                self.assertEqual(action('gmail', 'connect', 'expired', 1)[0], 409)
                state['active'] = False
                self.assertEqual(request('/api/features/connections/sources')[0], 401)
                self.assertEqual(action('zotero', 'disconnect', 'denied', 1)[0], 401)
                self.assertTrue(any('/gmail/' in url for _, url in state['calls']))
                self.assertTrue(any('/calendar/' in url for _, url in state['calls']))
                self.assertTrue(all(method == 'GET' or 'oauth2.googleapis.com/token' in url for method, url in state['calls']))
            finally:
                server.shutdown(); server.server_close(); thread.join(); personal_cleanup(); cleanup(); core.stop()
