"""U15/U01 HTTP projection backed by real Core Store and C1 ProfilesService."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from urllib.request import urlopen
from urllib.error import HTTPError

from assisthub_core.store import Store
from assisthub_core.ui26_profiles import NativeReadback
from adapters.capability_contracts.ui26_dispatch import select_seat, DispatchRejected
from deploy.mimi_cli.mimi_registry_features import build
from server.app import App, create_server
from server.features.org_formal.feature import register as org_routes
from server.features.target_role.feature import register as target_routes
from server.features.mimi_profiles.feature import register as profile_routes
from server.features.org_formal.registry import RegistryReader
from server.shared.profiles_host import ProfilesHost


class RegistryFeaturesTest(unittest.TestCase):
    def test_http_c1_registry_and_revocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # No git repository is required for the primary workspace.
            workspace = root / 'workspace'; workspace.mkdir()
            store = Store(root/'core.db', root/'blobs')
            scope = ('owner', 'default'); alive = [True]
            def identity(_):
                return dict(authenticated=True, principal=scope[0], profile=scope[1], allowed_seats=['mimi']) if alive[0] else None
            port = object()
            profiles = ProfilesHost(SimpleNamespace(store=store), selectors={scope:'owner'}, identity_for=identity,
                scopes={scope:dict(bindings={'mimi':'default'}, config_revision='1', native_port=port,
                    clients={'default':object()}, issuer_id='test', issuer_key=b'x'*32)})
            c1 = profiles.services[scope]
            reservation = c1.reserve('mimi', 'registry-proof')
            attempt = c1.mark_native_attempt(port, reservation['route_id'], reservation['revision'])
            route = c1.complete_native(port, NativeReadback(attempt['route_id'], attempt['attempt_id'],
                attempt['native_sid'], 'default', 'created'), attempt['revision'])
            options = build(state_dir=root, scope=scope, bindings={'mimi':'default'}, model_id='configured-model')
            config = options['registry']
            target = options['target_role']
            target['registry'] = lambda: RegistryReader(config['registry_path'], source_kind=config['source_kind'], source_id=config['source_id']).read()
            app = App(services={'org_formal':config, 'target_role':target, 'mimi_profiles':profiles})
            def facts(request):
                auth = identity(None)
                if auth: auth['allowed_sessions'] = profiles.bindings(auth)['allowed_sessions']
                return auth
            app.set_auth_provider(facts); org_routes(app); target_routes(app); profile_routes(app)
            server = create_server(app, 0); thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            base = 'http://127.0.0.1:' + str(server.server_port)
            def get(path):
                try:
                    with urlopen(base+path) as response: return response.status, json.load(response)
                except HTTPError as exc: return exc.code, json.load(exc)
            try:
                status, registry = get('/api/features/org_formal/registry'); self.assertEqual(status,200)
                status, targets = get('/api/features/target_role/targets'); self.assertEqual(status,200)
                status, c1_data = get('/api/features/mimi_profiles/bindings'); self.assertEqual(status,200)
                self.assertEqual(registry['source']['id'], '配置声明')
                self.assertEqual([s['seat_id'] for s in registry['seats']], ['mimi'])
                self.assertEqual(registry['seats'][0]['runtime_availability'], 'unknown')
                self.assertNotIn('permissions', registry['seats'][0])
                self.assertEqual(targets['version'], registry['version'])
                self.assertEqual(targets['seats'][0]['role_id'], 'mimi')
                self.assertFalse(targets['seats'][0]['available'])
                self.assertEqual(targets['seats'][0]['code'], 'ROLE_UNAVAILABLE')
                self.assertEqual(c1_data['bindings'], {'mimi':'default'})
                self.assertEqual(c1_data['routes'][0]['native_sid'], route['native_sid'])
                self.assertIn(route['native_sid'], c1_data['allowed_sessions'])
                projected = target['registry'](); projected['seats'][0]['role_id'] = 'mimi'
                auth = facts(None)
                with self.assertRaises(DispatchRejected) as changed:
                    select_seat(projected, 'mimi', 'stale', auth, target['roles']())
                self.assertEqual(changed.exception.code, 'SEAT_CHANGED')
                with self.assertRaises(DispatchRejected) as unknown:
                    select_seat(projected, 'mimi', registry['version'], auth, target['roles']())
                self.assertEqual(unknown.exception.code, 'ROLE_UNAVAILABLE')
                alive[0] = False
                for path in ('/api/features/org_formal/registry','/api/features/target_role/targets','/api/features/mimi_profiles/bindings'):
                    self.assertEqual(get(path)[0], 401)
                print('PROOF source=配置声明 version='+registry['version']+' role=mimi profile=default session='+route['native_sid']+' role_health=unknown stale=SEAT_CHANGED revoked=401')
            finally:
                server.shutdown(); server.server_close(); thread.join(); store.close()

    def test_invalid_scope_and_bindings(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bindings in ({'inherit':'default'}, {'mimi':'maint'}, {}):
                with self.assertRaises(ValueError): build(state_dir=Path(tmp), scope=('owner','default'), bindings=bindings)
            with self.assertRaises(ValueError): build(state_dir=Path(tmp), scope=('owner',''), bindings={'mimi':'default'})

if __name__ == '__main__': unittest.main()
