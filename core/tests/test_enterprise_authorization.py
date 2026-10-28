import unittest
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


if __name__ == '__main__':
    unittest.main()
