"""I0 host lease lifecycle; real P1/socket/clock, synthetic seat declarations."""
import os
from pathlib import Path
from dataclasses import replace
import sqlite3
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
BACKEND=Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend')).resolve()
sys.path[:0] = [str(BACKEND), str(Path(__file__).resolve().parent)]
from role_candidate import RoleCandidate, SEAT_A
from adapters.capability_contracts.ui26_dispatch import DispatchRejected


class RoleLeaseTests(unittest.TestCase):
    def candidate(self):
        temp = tempfile.TemporaryDirectory(prefix='u26-lease-', dir='/tmp')
        self.addCleanup(temp.cleanup)
        candidate = RoleCandidate(Path(temp.name).resolve(), 'synthetic-model', 'synthetic-owner')
        self.addCleanup(candidate.close)
        return candidate

    def deny(self, candidate):
        before = candidate.client.snapshot('i0-isolated').operations
        registry = dict(version='synthetic-v1', seats=[dict(seat_id=SEAT_A, status='active', role_id='i0-test-role-a')])
        with self.assertRaises(DispatchRejected) as rejected:
            candidate.dispatcher.admit(registry, candidate.roles,
                dict(authenticated=True, principal='synthetic-owner', allowed_seats=[SEAT_A]),
                SEAT_A, registry['version'], 'synthetic-session', 'must not dispatch')
        self.assertEqual(rejected.exception.code, 'DISPATCH_DENIED')
        self.assertEqual(before, candidate.client.snapshot('i0-isolated').operations)
        return str(rejected.exception)

    def test_close_joins_before_store_close_and_is_idempotent(self):
        candidate = self.candidate()
        self.assertTrue(candidate._lease_thread.is_alive())
        ctx = candidate.authority.resolve_channel(candidate.client._token)
        self.assertEqual((ctx.role, ctx.principal_ref), ('EXECUTOR', 'i0-test-executor'))
        candidate.close()
        self.assertFalse(candidate._lease_thread.is_alive())
        self.assertFalse(candidate.control._thread.is_alive())
        self.assertFalse(candidate.control.socket_path.exists())
        with sqlite3.connect(candidate.store.root / 'state.sqlite3') as db:
            self.assertEqual(db.execute('SELECT new_writes_stopped FROM metadata').fetchone()[0], 1)
        candidate.close()

    def test_native_stop_is_observed_and_target_denied(self):
        candidate = self.candidate()
        lease = candidate.store.lease('i0-isolated')
        result = candidate.store.stop_controller_writes('i0-isolated', 'i0-test-controller', 1,
            host_authority=candidate.authority)
        self.assertEqual(result.status, 'ok')
        candidate._lease_thread.join(lease.renew_after_seconds + 5)
        self.assertFalse(candidate._lease_thread.is_alive())
        self.assertIsNotNone(candidate.lease_failure)
        self.assertEqual(candidate.store.lease('i0-isolated'), lease)
        self.assertIn('stopped', self.deny(candidate))

    def test_revoked_owner_is_not_rebound_or_renewed(self):
        candidate = self.candidate()
        lease = candidate.store.lease('i0-isolated')
        # Synthetic host revocation removes authority; no successor grant or
        # epoch is created. Exercise the same native binding/lease checks.
        principal = candidate.authority.principals['i0-test-controller']
        candidate.authority.principals[principal.principal_ref] = replace(principal, role='READ_ONLY')
        candidate._lease_thread.join(lease.renew_after_seconds + 5)
        self.assertFalse(candidate._lease_thread.is_alive())
        self.assertIsNotNone(candidate.lease_failure)
        self.assertEqual(candidate.store.lease('i0-isolated'), lease)
        self.assertEqual(candidate._controller.controller_epoch, lease.controller_epoch)
        self.assertIn('denied', self.deny(candidate))

    def test_halted_maintenance_expires_and_never_revives(self):
        candidate = self.candidate()
        candidate._stop_lease_maintenance()
        lease = candidate.store.lease('i0-isolated')
        # Native Lease is fixed at 60/20; no short test TTL is supported.
        # Wait on real clocks rather than editing deadlines or scaling time.
        time.sleep(max(0, lease.expires_monotonic - time.monotonic()) + .2)
        result = candidate.store.renew_controller_lease('i0-isolated', 'i0-test-controller', 1,
            host_authority=candidate.authority)
        self.assertEqual((result.status, result.reason), ('stale', 'controller lease expired'))
        self.assertIn('controller lease expired', self.deny(candidate))
        self.assertEqual(candidate.store.lease('i0-isolated').expires_at, lease.expires_at)


if __name__ == '__main__':
    unittest.main(verbosity=2)
