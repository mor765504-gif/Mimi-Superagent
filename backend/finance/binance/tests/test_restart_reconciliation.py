"""Crash recovery through temporary SQLite and the existing mock transport only."""
import json
import shutil
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from test_binance import ORDER, make
from client import Unknown
from ledger import Ledger
from service import Service


class RestartReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.svc, self.fake, self.clock, self.tmp = make(live=True)
        self.addCleanup(shutil.rmtree, self.tmp)
        self.addCleanup(lambda: self.svc.ledger.db.close())

    def reopen(self):
        old = self.svc
        old.ledger.db.close()
        self.svc = Service(old.reader, old.executor,
                           Ledger(str(Path(self.tmp) / 'orders.sqlite'), clock=self.clock),
                           old.audit_path, live=True, clock=self.clock)

    def posts(self):
        return self.fake.paths('POST').count('/api/v3/order')

    def seed(self, status, **detail):
        self.svc.ledger.insert('original', 'original-key', 'BTCUSDC', 'BUY', 20,
                               status, 'live', 'original approval',
                               client_order_id='mimi-original', detail=detail)
        return dict(self.svc.ledger.get('original'))

    def test_crash_after_acceptance_reconciles_before_next_send(self):
        transport = self.fake

        def crash(method, url, headers, timeout):
            response = transport(method, url, headers, timeout)
            if method == 'POST' and '/api/v3/order?' in url:
                raise SystemExit('accepted, response lost in crash')
            return response

        self.svc.executor._transport = crash
        with self.assertRaises(SystemExit):
            self.svc.spot_order(dict(ORDER, execute=True))
        original = dict(self.svc.ledger.since(0)[0])
        self.assertEqual(original['status'], 'SUBMITTED')
        self.clock.t += 601
        self.reopen()
        self.svc.executor._transport = transport
        out = self.svc.spot_order(dict(ORDER, quote_amount=15, execute=True))
        recovered = dict(self.svc.ledger.get(original['request_id']))
        self.assertEqual(recovered['status'], 'FILLED')
        self.assertEqual(out['result'], 'REJECTED')
        self.assertIn('daily_limit', {c['check'] for c in out['checks'] if not c['ok']})
        self.assertEqual(self.posts(), 1)
        for field in ('request_id', 'client_order_id', 'idempotency_key', 'created_at', 'amount', 'reason', 'source'):
            self.assertEqual(original[field], recovered[field])
        lookups = [q for m, p, q, _ in self.fake.calls if m == 'GET' and p == '/api/v3/order']
        self.assertEqual(lookups[0]['origClientOrderId'], original['client_order_id'])

    def test_legacy_ambiguous_rows_never_use_updated_at_as_send_proof(self):
        for status in ('APPROVED', 'SUBMITTED', 'UNKNOWN'):
            with self.subTest(status=status):
                self.svc.ledger.db.execute('DELETE FROM orders')
                original = self.seed(status, approval_id='original-approval', budget='20', expires_at=1)
                self.clock.t += 86401
                self.reopen()
                for _ in range(2):
                    out = self.svc.spot_order(dict(ORDER, quote_amount=10, execute=True))
                    self.assertEqual(out['result'], 'REJECTED')
                    self.assertIn('no_unknown_orders', {c['check'] for c in out['checks'] if not c['ok']})
                self.assertEqual(dict(self.svc.ledger.get('original')), original)
                self.assertEqual(self.posts(), 0)
                self.svc.ledger.db.execute('DELETE FROM orders')

    def test_unavailable_lookup_retains_budget_and_blocks(self):
        original = self.seed('SUBMITTED')
        self.reopen()
        with patch.object(self.svc.executor, 'signed', side_effect=Unknown('lookup unavailable')):
            self.svc.reconcile()
            out = self.svc.spot_order(dict(ORDER, quote_amount=10, execute=True))
        self.assertEqual(out['result'], 'REJECTED')
        self.assertIn('no_unknown_orders', {c['check'] for c in out['checks'] if not c['ok']})
        self.assertEqual(self.posts(), 0)
        self.assertEqual(dict(self.svc.ledger.get('original')), original)
        self.assertEqual(sum(Decimal(r['amount']) for r in self.svc.ledger.used_since(0)), 20)

    def test_missing_client_identity_is_held_without_lookup(self):
        self.svc.ledger.insert('old', 'key', 'BTCUSDC', 'BUY', 20, 'SUBMITTED', 'live', 'old')
        self.svc.reconcile()
        self.assertNotIn('/api/v3/order', self.fake.paths())
        self.assertEqual(self.svc.spot_order(dict(ORDER, quote_amount=10, execute=True))['result'], 'REJECTED')
        self.assertEqual(self.posts(), 0)

    def test_approved_can_recover_positive_fill_without_sending(self):
        self.seed('APPROVED')
        self.fake.placed['mimi-original'] = {}
        self.reopen()
        self.svc.reconcile()
        self.assertEqual(self.svc.ledger.get('original')['status'], 'FILLED')
        self.assertEqual(self.posts(), 0)

    def test_known_submitted_is_not_declared_absent_later(self):
        self.seed('SUBMITTED', sent_by_ms=int(self.clock() * 1000))
        self.clock.t += 100
        self.svc.reconcile()
        self.assertEqual(self.svc.ledger.get('original')['status'], 'SUBMITTED')
        self.assertEqual(self.posts(), 0)

    def test_timeout_bound_survives_restart_and_releases_only_after_window(self):
        self.fake.order_mode = 'timeout'
        out = self.svc.spot_order(dict(ORDER, execute=True))
        original = dict(self.svc.ledger.get(out['request_id']))
        self.assertIn('sent_by_ms', json.loads(original['detail']))
        self.reopen()
        self.svc.reconcile()
        self.assertEqual(self.svc.ledger.get(out['request_id'])['status'], 'UNKNOWN')
        self.clock.t += 31
        self.svc.reconcile()
        self.assertEqual(self.svc.ledger.get(out['request_id'])['status'], 'REJECTED')
        self.assertEqual(self.posts(), 1)

    def test_status_reports_crash_remnants_as_unresolved(self):
        self.seed('SUBMITTED')
        self.reopen()
        self.assertEqual(self.svc.status()['unknown_orders'], 1)
