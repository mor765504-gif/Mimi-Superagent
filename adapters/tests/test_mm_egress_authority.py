"""B05 port-level tests; do not imply Core signer or provider is wired."""
import unittest
from unittest.mock import patch
from adapters.multimodal.egress_authority import EgressAuthority, EgressDenied


CLAIMS = dict(principal='user-1', task='task-1', source_ref='source-1',
              material_sha256='a' * 64, operation='asr', attempt_id='attempt-1',
              store_epoch='epoch-1')


class EgressAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.state = 'PREPARED'
        self.allowed = True
        self.reservations = 0
        self.clock = 1000
        def issue(request):
            if request != 'trusted-source':
                raise PermissionError('read ticket cannot issue egress')
            return dict(CLAIMS)
        def current(claims):
            return self.allowed and claims == CLAIMS
        def reserve(claims):
            self.reservations += 1
            if self.state != 'PREPARED' or claims != CLAIMS:
                return False
            self.state = 'UNKNOWN'
            return True
        self.guard = EgressAuthority(issue_verifier=issue, current_verifier=current,
            reserve_dispatch=reserve, attempt_state=lambda _: self.state,
            clock=lambda: self.clock)

    def test_one_durable_dispatch_then_read_only_reconciliation_and_bound_release(self):
        ticket = self.guard.issue('trusted-source')
        self.assertEqual(self.guard.require(ticket, claims=CLAIMS, stage='dispatch'), 'dispatch_once')
        self.assertEqual(self.state, 'UNKNOWN')
        with self.assertRaisesRegex(EgressDenied, 'not_replayable'):
            self.guard.require(ticket, claims=CLAIMS, stage='dispatch')
        self.assertEqual(self.guard.require(ticket, claims=CLAIMS, stage='resume'), 'reconcile_only')
        with self.assertRaisesRegex(EgressDenied, 'result_not_confirmed'):
            self.guard.require(ticket, claims=CLAIMS, stage='release')
        self.state = 'COMPLETED'
        self.assertEqual(self.guard.require(ticket, claims=CLAIMS, stage='release'), 'release_bound_result')
        self.assertEqual(self.reservations, 1)

    def test_read_ticket_does_not_grant_egress_and_no_reservation_occurs(self):
        with self.assertRaisesRegex(EgressDenied, 'issue_unavailable'):
            self.guard.issue('material-read-ticket')
        self.assertEqual(self.reservations, 0)

    def test_exact_identity_operation_and_store_epoch_are_bound(self):
        ticket = self.guard.issue('trusted-source')
        for key, value in [('principal','someone-else'),('task','other-task'),
                           ('source_ref','source-2'),('material_sha256','b'*64),
                           ('operation','ocr'),('attempt_id','different'),('store_epoch','old')]:
            with self.subTest(key=key), self.assertRaisesRegex(EgressDenied, 'binding_or_expiry_invalid'):
                self.guard.require(ticket, claims=dict(CLAIMS, **{key:value}), stage='dispatch')
        self.assertEqual(self.reservations, 0)

    def test_current_revocation_denies_resume_and_result_release(self):
        ticket = self.guard.issue('trusted-source')
        self.guard.require(ticket, claims=CLAIMS, stage='dispatch')
        self.allowed = False
        for stage in ('dispatch','resume','release'):
            with self.subTest(stage=stage), self.assertRaisesRegex(EgressDenied,'current_authority_required'):
                self.guard.require(ticket, claims=CLAIMS, stage=stage)
        self.assertEqual(self.reservations, 1)

    def test_old_attempt_and_expired_or_revoked_ticket_refuse(self):
        ticket = self.guard.issue('trusted-source')
        self.clock += 600
        with self.assertRaisesRegex(EgressDenied, 'binding_or_expiry_invalid'):
            self.guard.require(ticket, claims=CLAIMS, stage='dispatch')
        fresh = self.guard.issue('trusted-source')
        self.guard.revoke(fresh)
        with self.assertRaisesRegex(EgressDenied,'ticket_invalid'):
            self.guard.require(fresh, claims=CLAIMS, stage='release')

    def test_revocation_during_durable_reservation_denies_provider_dispatch(self):
        ticket = self.guard.issue('trusted-source')
        def revoke_after_reserve(claims):
            self.state = 'UNKNOWN'
            self.allowed = False
            self.reservations += 1
            return True
        with patch.object(self.guard, '_reserve', side_effect=revoke_after_reserve):
            with self.assertRaisesRegex(EgressDenied, 'current_authority_required'):
                self.guard.require(ticket, claims=CLAIMS, stage='dispatch')
        self.assertEqual(self.reservations, 1)
        self.assertEqual(self.state, 'UNKNOWN')
        self.allowed = True
        with self.assertRaisesRegex(EgressDenied, 'not_replayable'):
            self.guard.require(ticket, claims=CLAIMS, stage='dispatch')

    def test_unknown_reservation_failure_not_retried(self):
        ticket = self.guard.issue('trusted-source')
        with patch.object(self.guard, '_reserve', side_effect=OSError('indeterminate')):
            with self.assertRaisesRegex(EgressDenied,'reservation_unknown'):
                self.guard.require(ticket, claims=CLAIMS, stage='dispatch')
        with self.assertRaisesRegex(EgressDenied,'not_replayable'):
            self.guard.require(ticket, claims=CLAIMS, stage='dispatch')

    def test_forked_process_and_invalid_claims_fail_closed(self):
        ticket = self.guard.issue('trusted-source')
        with patch('adapters.multimodal.egress_authority.os.getpid',return_value=-1):
            with self.assertRaisesRegex(EgressDenied,'process_changed'):
                self.guard.require(ticket, claims=CLAIMS, stage='dispatch')
        with self.assertRaisesRegex(EgressDenied,'claims_invalid'):
            self.guard.require(ticket, claims=dict(CLAIMS, operation='read'), stage='dispatch')
        self.assertEqual(self.reservations, 0)


if __name__ == '__main__':
    unittest.main()
