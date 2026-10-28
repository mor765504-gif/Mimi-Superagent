import unittest
import pathlib
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone, tzinfo

from assisthub_core.enterprise_auth.grants import Grant, AuthoritySnapshot
from assisthub_core.enterprise_auth.policy import Policy

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
GRANT = Grant('org', 'alice', 'reader', 'document', 'doc', 'read', NOW + timedelta(seconds=1), False)


class FakeAuthority:
    def __init__(self, snapshot):
        self.snapshot = snapshot
    def current(self):
        if isinstance(self.snapshot, Exception):
            raise self.snapshot
        return self.snapshot


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.port = FakeAuthority(AuthoritySnapshot('alice', True, (GRANT,)))
        self.policy = Policy(self.port)
        self.request = dict(domain='org', role='reader', object_kind='document', object_id='doc', action='read', now=NOW)

    def check(self, **changes):
        return self.policy.authorize(**(self.request | changes))

    def test_exact_scope_and_principal(self):
        self.assertTrue(self.check().allowed)
        for key in ('domain', 'role', 'object_kind', 'object_id', 'action'):
            self.assertFalse(self.check(**{key: 'other'}).allowed)
        self.port.snapshot = AuthoritySnapshot('bob', True, (GRANT,))
        self.assertFalse(self.check().allowed)
        with self.assertRaises(TypeError):
            self.check(principal='alice')

    def test_same_id_different_kind_does_not_authorize_or_revoke(self):
        self.assertFalse(self.check(object_kind='folder').allowed)
        self.port.snapshot = AuthoritySnapshot('alice', True, (
            GRANT, replace(GRANT, object_kind='folder', revoked=True)))
        self.assertTrue(self.check().allowed)
        self.assertFalse(self.check(object_kind='folder').allowed)

    def test_broken_timezone_fails_closed(self):
        class BrokenTimezone(tzinfo):
            def utcoffset(self, dt):
                raise ValueError('bad timezone')

        bad = NOW.replace(tzinfo=BrokenTimezone())
        self.assertEqual(self.check(now=bad).reason, 'invalid_request')
        self.port.snapshot = AuthoritySnapshot('alice', True, (replace(GRANT, expires_at=bad),))
        self.assertEqual(self.check().reason, 'authority_unavailable')

    def test_current_authority_revocation_and_expiry(self):
        self.assertTrue(self.check().allowed)
        self.port.snapshot = AuthoritySnapshot('alice', True, (replace(GRANT, revoked=True),))
        self.assertFalse(self.check().allowed)
        self.port.snapshot = AuthoritySnapshot('alice', True, (GRANT, replace(GRANT, revoked=True)))
        self.assertFalse(self.check().allowed)
        self.port.snapshot = AuthoritySnapshot('alice', True, (GRANT,))
        self.assertFalse(self.check(now=GRANT.expires_at).allowed)
        self.port.snapshot = AuthoritySnapshot('alice', False, (GRANT,))
        self.assertFalse(self.check().allowed)

    def test_unknown_unavailable_and_malformed_fail_closed(self):
        for value in (None, RuntimeError(), AuthoritySnapshot('', True, (GRANT,)),
                      AuthoritySnapshot('alice', True, (GRANT, replace(GRANT, revoked=None))),
                      AuthoritySnapshot('alice', True, (replace(GRANT, expires_at=NOW.replace(tzinfo=None)),))):
            self.port.snapshot = value
            self.assertFalse(self.check().allowed)
        self.assertFalse(self.check(now=NOW.replace(tzinfo=None)).allowed)
        self.assertFalse(self.check(domain=' ').allowed)


# These cross-package tests run when the T01-H and I-D candidates are present
# in the same source tree. The standalone T01-P package does not contain them.
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
HAS_CONSUMER = (ROOT / 'deploy/mimi_cli/enterprise_binding.py').is_file()
HAS_CONTRACT = (ROOT / 'core/assisthub_core/enterprise_contracts.py').is_file()
if HAS_CONSUMER and HAS_CONTRACT:
    from deploy.mimi_cli import enterprise_binding as binding_module
    from deploy.mimi_cli.enterprise_binding import EnterpriseBinding, HostBinding
    from assisthub_core.enterprise_contracts import fixture_matches_allow, make_ca_response


@unittest.skipUnless(HAS_CONSUMER and HAS_CONTRACT, 'requires T01-H and I-D candidates')
class ProducerConsumerTests(unittest.TestCase):
    def setUp(self):
        class Host:
            def __init__(self):
                self.binding = HostBinding('org', 'alice', 's1', 1)
            def current(self):
                return self.binding

        self.host = Host()
        self.authority = FakeAuthority(AuthoritySnapshot('alice', True, (GRANT,)))
        self.requests = []
        authority, requests = self.authority, self.requests

        class FixtureAdapter:
            # Test-only adapter: role and clock are trusted inputs, not caller
            # assertions. Production still needs a trusted binding and fence.
            def authorize(self, request):
                requests.append(request)
                snapshot = authority.current()
                if not isinstance(snapshot, AuthoritySnapshot) or snapshot.principal != request['principal']['id']:
                    return make_ca_response(request, 'deny', 'principal_mismatch')
                decision = Policy(authority).authorize(
                    domain=request['customer']['id'], role='reader',
                    object_kind=request['object']['kind'], object_id=request['object']['id'],
                    action=request['action'], now=NOW)
                return make_ca_response(request, 'allow' if decision.allowed else 'deny',
                                        None if decision.allowed else decision.reason)

        self.consumer = EnterpriseBinding(self.host, FixtureAdapter(), fixture_matches_allow)

    def check(self, session='s1', generation=1, kind='document'):
        return self.consumer.project(session, generation, kind, 'doc', 'read')

    def test_final_request_checked_and_full_object_bound(self):
        self.assertTrue(self.check())
        self.assertFalse(self.check(kind='folder'))
        self.assertEqual(self.requests[-1]['object'], {'kind': 'folder', 'id': 'doc'})
        self.authority.snapshot = AuthoritySnapshot('alice', True, (
            GRANT, replace(GRANT, object_kind='folder', revoked=True)))
        self.assertTrue(self.check())
        self.assertFalse(self.check(kind='folder'))
        self.assertEqual(len(self.requests), 4)

    def test_domain_switch_and_principal_mismatch(self):
        self.assertTrue(self.check())
        self.host.binding = HostBinding('other', 'bob', 's2', 2)
        self.assertFalse(self.check())
        self.assertFalse(self.check('s2', 2))
        self.authority.snapshot = AuthoritySnapshot('bob', True, (
            replace(GRANT, domain='other', principal='bob'),))
        self.assertTrue(self.check('s2', 2))
        self.assertEqual(self.requests[-1]['customer'], {'id': 'other'})
        self.assertEqual(self.requests[-1]['principal'], {'id': 'bob'})
        self.assertFalse(self.check())

    def test_revocation_is_rechecked_at_final_request(self):
        self.assertTrue(self.check())
        self.authority.snapshot = AuthoritySnapshot('alice', True, (replace(GRANT, revoked=True),))
        self.assertFalse(self.check())
        self.authority.snapshot = AuthoritySnapshot('alice', True, (GRANT,))
        self.assertTrue(self.check())
        self.assertEqual(len(self.requests), 3)


@unittest.skipUnless(HAS_CONSUMER and HAS_CONTRACT and
                     hasattr(binding_module if HAS_CONSUMER and HAS_CONTRACT else None, 'CurrentPolicyProjection'),
                     'requires T01-H current policy projection')
class CurrentProjectionTests(unittest.TestCase):
    def setUp(self):
        class Source:
            def current(self):
                return self.value

        self.source = Source()
        self.binding = HostBinding('org', 'alice', 's1', 1)
        self.source.value = binding_module.TrustedProjection(
            self.binding, 'reader', AuthoritySnapshot('alice', True, (GRANT,)))
        self.check = binding_module.CurrentPolicyProjection(self.source, self.binding, Policy, lambda: NOW)

    def test_final_request_object_kind_and_revocation(self):
        self.assertTrue(self.check('document', 'doc', 'read'))
        self.assertFalse(self.check('folder', 'doc', 'read'))
        self.source.value = replace(self.source.value, authority=AuthoritySnapshot(
            'alice', True, (GRANT, replace(GRANT, object_kind='folder', revoked=True))))
        self.assertTrue(self.check('document', 'doc', 'read'))
        self.source.value = replace(self.source.value, authority=AuthoritySnapshot(
            'alice', True, (replace(GRANT, revoked=True),)))
        self.assertFalse(self.check('document', 'doc', 'read'))

    def test_switch_invalidates_old_request_and_binds_new_principal(self):
        other = HostBinding('other', 'bob', 's2', 2)
        self.source.value = binding_module.TrustedProjection(other, 'reader',
            AuthoritySnapshot('bob', True, (replace(GRANT, domain='other', principal='bob'),)))
        self.assertFalse(self.check('document', 'doc', 'read'))
        new_check = binding_module.CurrentPolicyProjection(self.source, other, Policy, lambda: NOW)
        self.assertTrue(new_check('document', 'doc', 'read'))
        self.source.value = replace(self.source.value, authority=AuthoritySnapshot('alice', True, (GRANT,)))
        self.assertFalse(new_check('document', 'doc', 'read'))

    def test_change_during_policy_check_denies(self):
        source = self.source
        class ChangingPolicy(Policy):
            def authorize(self, **request):
                result = super().authorize(**request)
                source.value = replace(source.value, authority=AuthoritySnapshot(
                    'alice', True, (replace(GRANT, revoked=True),)))
                return result
        check = binding_module.CurrentPolicyProjection(source, self.binding, ChangingPolicy, lambda: NOW)
        self.assertFalse(check('document', 'doc', 'read'))


if __name__ == '__main__':
    unittest.main()
