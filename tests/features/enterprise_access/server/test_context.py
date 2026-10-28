"""Run: D03_BACKEND_ROOT=<T01-H root> python -m unittest discover -s tests/features/enterprise_access/server."""
import os
from pathlib import Path
import sys
import unittest

backend = os.environ.get('D03_BACKEND_ROOT')
if not backend or not (Path(backend) / 'deploy/mimi_cli/enterprise_binding.py').is_file():
    raise RuntimeError('Set D03_BACKEND_ROOT to the T01-H backend source root')
sys.path.insert(0, str(Path(backend).resolve()))
sys.path.insert(0, str(Path(backend).resolve() / 'core'))
from deploy.mimi_cli.enterprise_binding import HostBinding, TrustedProjection, CurrentPolicyProjection
from server.app import App, Request
from server.features.enterprise_access.feature import BASE, HostAccess, register
from server.shared.transport import ApiError


def context(principal='alice', session='s1', customer='tenant-a'):
    return {'version': 'enterprise-context/1', 'session_id': session,
            'customer_id': customer, 'principal_id': principal,
            'capabilities': {'finance': 'available', 'meetings': 'paused', 'browser': 'unconfigured'}}


class Routes(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.result = context()
        self.identity = {'authenticated': True, 'principal': 'alice', 'profile': 'p'}
        self.app = App(fixture=True, services={'enterprise_access': self.read})
        self.app.set_auth_provider(lambda request: self.identity)
        register(self.app)

    def read(self, auth):
        self.calls.append(auth)
        return self.result

    def request(self, query=None, body=None, raw=b''):
        return self.app.handle(Request('GET', BASE, query or {}, {}, body, body=raw))[1]

    def error(self, status, **kwargs):
        with self.assertRaises(ApiError) as raised:
            self.request(**kwargs)
        self.assertEqual(raised.exception.status, status)
        return raised.exception

    def test_projection_and_repeated_current_reads(self):
        self.result.update(credentials={'token': 'secret'}, other_principal='bob',
                           resources=[{'token': 'secret', 'principal': 'bob'}])
        self.assertEqual(self.request(), context())
        self.result = context(session='s2', customer='tenant-b')
        self.result['capabilities'] = dict(finance='retired', meetings='failed', browser='available')
        self.assertEqual(self.request(), self.result)
        self.assertEqual(len(self.calls), 2)

    def test_no_client_fields_or_anonymous_fixture_bypass(self):
        for kwargs in ({'query': {'customer_id': ['other']}}, {'body': {'principal_id': 'bob'}}, {'raw': b'{}'}):
            self.error(400, **kwargs)
        self.assertEqual(self.calls, [])
        self.identity = None
        self.error(401)
        self.assertEqual(self.calls, [])

    def test_missing_and_failing_service(self):
        self.app.services.clear()
        self.error(503)
        def fail(auth):
            raise RuntimeError('secret in error')
        self.app.services['enterprise_access'] = fail
        self.assertNotIn('secret', self.error(503).message)
        self.app.services['enterprise_access'] = lambda auth: (_ for _ in ()).throw(PermissionError())
        self.error(403)
        self.app.services['enterprise_access'] = lambda auth: (_ for _ in ()).throw(ApiError(503, 'secret', 'secret', {'token': 'secret'}))
        self.assertNotIn('secret', str(self.error(503).payload()))

    def test_invalid_or_wrong_identity_fail_closed(self):
        for result in (context(principal='bob'), context(session=''),
                       dict(context(), version='other'),
                       dict(context(), capabilities={'finance': 'available'}),
                       dict(context(), capabilities=dict(finance='yes', meetings='paused', browser='failed'))):
            self.result = result
            self.error(502)

    def test_host_bridge_uses_only_trusted_selector(self):
        received = []
        bridge = HostAccess(lambda operation, payload: received.append((operation, payload)) or context(),
                            lambda auth: {('alice', 'p'): 'trusted-scope'}.get((auth['principal'], auth['profile'])))
        self.app.services['enterprise_access'] = bridge
        self.assertEqual(self.request(), context())
        self.assertEqual(received, [('enterprise_access', {'selector': 'trusted-scope', 'operation': 'read_context', 'args': {}})])
        self.identity = {'authenticated': True, 'principal': 'bob', 'profile': 'p'}
        self.error(503)
        self.assertEqual(len(received), 1)

    def test_optional_operations_are_validated_and_never_change_capabilities(self):
        self.assertNotIn('operations', self.request())
        self.result['operations'] = {'list_materials': 'available', 'answer': 'unconfigured',
                                     'load_transcript': 'available', 'confirm_action': 'paused',
                                     'revise': 'retired', 'export': 'failed'}
        self.result['capabilities'].update(finance='available', meetings='available')
        self.assertEqual(self.request(), self.result)
        for invalid in (None, [], {'token': 'available'}, {'answer': 'secret'},
                        {'answer': {'status': 'available', 'credential': 'secret'}}):
            self.result['operations'] = invalid
            self.error(502)

    def test_core_operations_project_with_explicit_states_and_reject_unknown(self):
        operations = {'revise_cell': 'available', 'receipt': 'paused',
                      'receipt_by_key': 'unconfigured'}
        self.result['operations'] = operations
        status, body = self.app.handle(Request('GET', BASE, {}, {}))
        self.assertEqual(status, 200)
        self.assertEqual(body['operations'], operations)
        self.result['operations'] = {**operations, 'receipt_by_keys': 'available'}
        self.error(502)
        self.result['operations'] = {**operations, 'receipt': 'unknown'}
        self.error(502)

    def test_current_policy_projection_denial_switch_and_recovery(self):
        binding = HostBinding('tenant-a', 'alice', 's1', 1)
        authority = type('Authority', (), {'principal': 'alice', 'allowed': True})()
        projection = TrustedProjection(binding, 'owner', authority)
        source = type('Source', (), {'current': lambda obj: obj.value})()
        source.value = projection
        class Policy:
            def __init__(self, source): self.source = source
            def authorize(self, **kwargs):
                return type('Decision', (), {'allowed': self.source.current().allowed})()
        check = CurrentPolicyProjection(source, binding, Policy, lambda: None)
        def trusted(auth):
            if not check('enterprise', 'context', 'read'):
                raise PermissionError()
            return context()
        self.app.services['enterprise_access'] = trusted
        self.assertEqual(self.request(), context())
        authority.allowed = False
        self.error(403)
        authority.allowed = True
        source.value = TrustedProjection(HostBinding('tenant-b', 'bob', 's2', 2), 'owner', authority)
        self.error(403)
        source.value = projection
        self.assertEqual(self.request(), context())
        reads = iter((projection, None))
        source.current = lambda: next(reads)
        self.error(403)


@unittest.skipUnless((Path(backend) / 'deploy/mimi_cli/enterprise_service.py').is_file(),
                     'paired Core enterprise service not present in D03_BACKEND_ROOT')
class ActualCoreIntegration(unittest.TestCase):
    def test_real_core_host_current_operations_with_synthetic_authority(self):
        from contextlib import contextmanager
        from datetime import datetime, timedelta, timezone
        from tempfile import TemporaryDirectory
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
        from assisthub_core.service_host import CoreServiceHost
        from assisthub_core.store import Store
        from deploy.mimi_cli.enterprise_service import bind_enterprise
        from server.shared.ui26_host import PrivilegedClient

        now = datetime.now(timezone.utc)
        binding = HostBinding('synthetic-domain', 'alice', 'synthetic-session', 1)
        grant = Grant('synthetic-domain', 'alice', 'owner', 'enterprise', 'context', 'read',
                      now + timedelta(days=1), False)
        source = type('Source', (), {})()
        source.value = TrustedProjection(binding, 'owner', AuthoritySnapshot('alice', True, (grant,)))
        source.current = lambda: source.value
        @contextmanager
        def session(selector):
            yield (source, binding) if selector == 'trusted' else None
        lifecycle = {}
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'core.db', Path(tmp) / 'blobs')
            try:
                host = CoreServiceHost(store, scopes={})
                bind_enterprise(host, session, clock=lambda: now,
                                material_listing=lambda customer: [],
                                finance_key=lambda customer, document: 'synthetic-key',
                                lifecycle_status=lambda domain, operation: lifecycle.get(operation))
                client = PrivilegedClient(host)
                bridge = HostAccess(client.call, lambda auth: 'trusted')
                app = App(services={'enterprise_access': bridge})
                app.set_auth_provider(lambda _: {'authenticated': True, 'principal': 'alice', 'profile': 'p'})
                register(app)
                def read():
                    return app.handle(Request('GET', BASE, {}, {}))[1]
                first = read()
                self.assertEqual(first['capabilities']['finance'], 'available')
                self.assertEqual(first['capabilities']['meetings'], 'available')
                self.assertEqual(first['operations']['list_materials'], 'available')
                self.assertEqual(first['operations']['load_transcript'], 'available')
                self.assertEqual(first['operations']['answer'], 'unconfigured')
                self.assertEqual(first['operations']['confirm_action'], 'available')
                self.assertEqual(first['operations']['receipt'], 'available')
                self.assertEqual(first['operations']['receipt_by_key'], 'available')
                lifecycle['answer'] = 'paused'
                second = read()
                self.assertEqual(second['operations']['answer'], 'paused')
                self.assertEqual(second['capabilities']['finance'], 'available')
                source.value = TrustedProjection(binding, 'owner', AuthoritySnapshot('alice', False, ()))
                with self.assertRaises(ApiError) as denied:
                    read()
                self.assertEqual(denied.exception.status, 403)
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
