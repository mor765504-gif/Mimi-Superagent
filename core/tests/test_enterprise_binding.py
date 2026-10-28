import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from assisthub_core.enterprise_contracts import fixture_matches_allow, make_ca_response
from deploy.mimi_cli.enterprise_binding import (EnterpriseBinding, HostBinding,
                                                CurrentPolicyProjection, TrustedProjection)


class Host:
    def __init__(self):
        self.binding = HostBinding('customer-a', 'alice', 's1', 1)
    def current(self):
        return self.binding


class Policy:
    def __init__(self):
        self.allowed = True
        self.requests = []
        self.fail = False
    def authorize(self, request):
        self.requests.append(request)
        if self.fail:
            raise RuntimeError('unavailable')
        return make_ca_response(request, 'allow' if self.allowed else 'deny',
                                None if self.allowed else 'revoked')


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.host, self.policy = Host(), Policy()
        self.binding = EnterpriseBinding(self.host, self.policy, fixture_matches_allow)
    def check(self, session='s1', generation=1):
        return self.binding.project(session, generation, 'document', '42', 'read')
    def test_current_policy_revoke_and_recover_without_cache(self):
        self.assertTrue(self.check())
        self.assertTrue(self.check())
        self.policy.allowed = False
        self.assertFalse(self.check())
        self.policy.fail = True
        self.assertFalse(self.check())
        self.policy.fail = False
        self.policy.allowed = True
        self.assertTrue(self.check())
        self.assertEqual(len(self.policy.requests), 5)
    def test_switch_and_old_session_cannot_restore_identity(self):
        self.assertTrue(self.check())
        self.host.binding = HostBinding('customer-b', 'bob', 's2', 2)
        self.assertFalse(self.check())
        self.assertTrue(self.check('s2', 2))
        self.assertEqual(self.policy.requests[-1]['customer'], {'id': 'customer-b'})
        self.assertEqual(self.policy.requests[-1]['principal'], {'id': 'bob'})
        self.host.binding = HostBinding('customer-a', 'alice', 's1', 3)
        self.assertFalse(self.check())
        self.assertTrue(self.check('s1', 3))
    def test_mismatch_mutation_and_host_change_fail_closed(self):
        def mismatch(request):
            request['object']['kind'] = 'other'
            return make_ca_response(request, 'allow')
        self.policy.authorize = mismatch
        self.assertFalse(self.check())
        def switching(request):
            self.host.binding = HostBinding('customer-b', 'bob', 's2', 2)
            return make_ca_response(request, 'allow')
        self.policy.authorize = switching
        self.assertFalse(self.check())
    def test_invalid_and_unavailable_host(self):
        self.assertFalse(self.check(generation=True))
        self.host.binding = None
        self.assertFalse(self.check())
        self.host.current = lambda: 1 / 0
        self.assertFalse(self.check())


class CanonicalPolicyIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Load the T01-P owner's current modules without replacing I-D's package.
        import types
        path = pathlib.Path('/Users/run176504/Documents/Codex/assisthub-wt/d03-t01p-20261029/core/assisthub_core/enterprise_auth')
        package = types.ModuleType('_t01p_policy_test')
        package.__path__ = [str(path)]
        sys.modules[package.__name__] = package
        for name in ('grants', 'policy'):
            spec = importlib.util.spec_from_file_location(package.__name__ + '.' + name, path / (name + '.py'))
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            setattr(cls, name, module)

    def test_current_policy_and_host_switch_revoke(self):
        from dataclasses import replace
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        grant = self.grants.Grant('a', 'alice', 'reader', 'document', '42', 'read',
                                  now + timedelta(days=1), False)
        authority = self.grants.AuthoritySnapshot('alice', True, (grant,))
        class Source:
            def current(self):
                return self.value
        source = Source()
        old = HostBinding('a', 'alice', 's1', 1)
        source.value = TrustedProjection(old, 'reader', authority)
        check = CurrentPolicyProjection(source, old, self.policy.Policy, lambda: now)
        self.assertTrue(check('document', '42', 'read'))
        self.assertFalse(check('folder', '42', 'read'))
        source.value = TrustedProjection(old, 'reader', replace(authority, grants=(replace(grant, revoked=True),)))
        self.assertFalse(check('document', '42', 'read'))
        source.value = TrustedProjection(HostBinding('b', 'bob', 's2', 2), 'reader', authority)
        self.assertFalse(check('document', '42', 'read'))
        source.value = TrustedProjection(HostBinding('a', 'alice', 's1', 3), 'reader', authority)
        self.assertFalse(check('document', '42', 'read'))
        newer = CurrentPolicyProjection(source, source.value.binding, self.policy.Policy, lambda: now)
        self.assertTrue(newer('document', '42', 'read'))
        source.value = None
        self.assertFalse(check('document', '42', 'read'))

    def test_change_during_policy_is_denied(self):
        from datetime import datetime, timedelta, timezone
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        grant = self.grants.Grant('a', 'alice', 'reader', 'document', '42', 'read', now + timedelta(days=1), False)
        current = TrustedProjection(HostBinding('a', 'alice', 's1', 1), 'reader',
                                    self.grants.AuthoritySnapshot('alice', True, (grant,)))
        class Source:
            calls = 0
            def current(self):
                self.calls += 1
                return current if self.calls == 1 else None
        self.assertFalse(CurrentPolicyProjection(Source(), current.binding, self.policy.Policy, lambda: now)('document', '42', 'read'))


if __name__ == '__main__':
    unittest.main()
