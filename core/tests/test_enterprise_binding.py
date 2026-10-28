import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
# Load the existing I-D fixture as a package so its relative import remains real.
ID_CORE = pathlib.Path('/Users/run176504/Documents/Codex/assisthub-wt/d03-i-d-20261029/core')
sys.path.insert(0, str(ID_CORE))
from assisthub_core.enterprise_contracts import fixture_matches_allow, make_ca_response
from deploy.mimi_cli.enterprise_binding import EnterpriseBinding, HostBinding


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


if __name__ == '__main__':
    unittest.main()
