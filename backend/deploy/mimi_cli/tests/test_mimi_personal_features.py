"""Actual App/Core with a disposable, controlled Zotero SQLite library."""
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from assisthub_core.server import CoreServer
from assisthub_core.service_host import ServiceRejected
from adapters.ui26_connections import ConnectionError
from deploy.mimi_cli.mimi_personal_features import build
from server.app import create_server
from server.shared.ui26_host import create_application

ROOT = Path(__file__).resolve().parents[4] / 'frontend'
SCOPE = ('owner', 'default')
SELECTOR = 'live-owner'


class PersonalFeatures(unittest.TestCase):
    def test_http_core_persistence_and_revocation(self):
        with tempfile.TemporaryDirectory(prefix='mp-', dir='/tmp') as tmp:
            root = Path(tmp)
            library = root/'library.sqlite'
            with sqlite3.connect(library) as db:
                db.executescript('CREATE TABLE libraries(libraryID INTEGER); CREATE TABLE items(itemID INTEGER, libraryID INTEGER); INSERT INTO libraries VALUES(7);')
            active = [True]
            def identity(selector):
                return dict(authenticated=True, principal='owner', profile='default') if active[0] and selector == SELECTOR else None
            sources = {'zotero': {'config': {'path': library, 'library_id': 7}, 'grants': ['read', 'connect', 'disconnect']}}
            def start():
                core = CoreServer(root/'core.db', root/'blobs', root/'core.sock', host_socket_path=root/'host.sock')
                core.start()
                options, cleanup = build(identity, profile={'profile_id':'default'}, timezone='UTC', sources=sources)
                app = create_application(core.services, root=ROOT, identity_for=identity,
                    verify_session=lambda request: SELECTOR, native_for=lambda _: None,
                    selectors={SCOPE: SELECTOR}, **options)
                server = create_server(app, port=0)
                thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
                return core, server, thread, cleanup, app
            def stop(parts):
                core, server, thread, cleanup, app = parts
                server.shutdown(); server.server_close(); thread.join(); cleanup(); core.stop()
            def request(parts, path, data=None, method=None):
                raw = json.dumps(data).encode() if data is not None else None
                req = Request('http://127.0.0.1:%d%s' % (parts[1].server_port, path), data=raw,
                    method=method, headers={'Content-Type':'application/json'} if raw else {})
                try: response = urlopen(req, timeout=10)
                except HTTPError as exc: response = exc
                with response: return response.status, json.loads(response.read())
            parts = start()
            try:
                status, initial = request(parts, '/api/features/preferences')
                self.assertEqual((status, initial['version'], initial['timezone']), (200, 0, 'UTC'))
                payload = dict(changes={'proactive_suggestions_enabled':True}, expected_version=0, request_key='preference-1')
                status, saved = request(parts, '/api/features/preferences', payload, 'PATCH')
                self.assertEqual(status, 200); self.assertEqual(saved['preferences']['version'], 1)
                payload['request_key'] = 'stale'; payload['changes'] = {'proactive_suggestions_enabled':False}
                self.assertEqual(request(parts, '/api/features/preferences', payload, 'PATCH')[0], 409)
                status, listing = request(parts, '/api/features/connections/sources')
                self.assertEqual(status, 200)
                self.assertEqual(len(listing['sources']), 5)
                zotero = next(item for item in listing['sources'] if item['source']=='zotero')
                self.assertTrue(zotero['healthy']); self.assertFalse(zotero['full_ready'])
                gmail = next(item for item in listing['sources'] if item['source']=='gmail')
                self.assertFalse(gmail['configured']); self.assertEqual(gmail['reason'], 'source_configuration_missing')
                status, result = request(parts, '/api/features/connections/action', dict(source='zotero', operation='connect', request_key='zotero-1', expected_version=0))
                self.assertEqual(status, 200); self.assertTrue(result['current']['full_ready'])
                self.assertEqual(result['current']['binding_target'], 'library:7')
                source, observed = parts[4].services['connections'].read_binding(identity(SELECTOR), 'zotero')
                self.assertEqual(observed['target'], 'library:7')
                with self.assertRaises(ConnectionError):
                    parts[4].services['connections'].read_binding(identity(SELECTOR), 'zotero', permission='receive')
                status, _ = request(parts, '/api/features/connections/action', dict(source='zotero', operation='disconnect', request_key='stale-zotero', expected_version=0))
                self.assertEqual(status, 409)
                active[0] = False
                self.assertEqual(request(parts, '/api/features/preferences')[0], 401)
                self.assertEqual(request(parts, '/api/features/connections/sources')[0], 401)
                with self.assertRaises(ServiceRejected):
                    parts[0].services.call('ui26_preferences', dict(selector=SELECTOR,operation='get',args={}), privileged=True)
                denied = parts[0].services.call('ui26_connections', dict(selector=SELECTOR,operation='list',args={}), privileged=True)
                self.assertEqual(denied['connection_error']['code'], 'host_selector_unknown')
                active[0] = True
            finally: stop(parts)
            parts = start()
            try:
                status, data = request(parts, '/api/features/preferences')
                self.assertEqual(status, 200); self.assertTrue(data['values']['proactive_suggestions_enabled']); self.assertEqual(data['version'], 1)
                _, listing = request(parts, '/api/features/connections/sources')
                zotero = next(item for item in listing['sources'] if item['source']=='zotero')
                self.assertTrue(zotero['full_ready']); self.assertEqual(zotero['version'], 1)
            finally: stop(parts)

    def test_timezone_precedence_and_unknown_source(self):
        current = lambda _: dict(authenticated=True, principal='owner', profile='default')
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory)/'config.yaml'
            config.write_text('timezone: Europe/Paris\n')
            options, cleanup = build(current, profile={'profile_id':'default'}, kernel_config=config)
            self.assertEqual(options['preference_profiles'][SELECTOR]['profile']['timezone'], 'Europe/Paris')
            options, cleanup = build(current, profile={'timezone':'Europe/London'}, kernel_config=config, timezone='UTC')
            self.assertEqual(options['preference_profiles'][SELECTOR]['profile']['timezone'], 'UTC')
            with self.assertRaisesRegex(ValueError, 'unknown_source_configuration'):
                build(current, profile={}, sources={'model': {}})

    def test_invalid_identity_and_timezone(self):
        with self.assertRaisesRegex(ValueError, 'current_owner_identity_required'):
            build(lambda _: None, profile={})
        with self.assertRaisesRegex(ValueError, 'trusted_timezone_invalid'):
            build(lambda _: dict(authenticated=True,principal='owner',profile='default'), profile={}, timezone='Invalid/Zone')
