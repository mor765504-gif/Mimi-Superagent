"""Revocation GC: unknown is retention plus a visible failure, never permission."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from adapters.share_intake.cache import SnapshotStore, SNAPSHOT_TTL
from adapters.share_intake.delivery_recovery import snapshot_material
from adapters.share_intake.service import ShareIntake

NOW = datetime(2026, 10, 19, tzinfo=timezone.utc)


class RevocationGCTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.store = SnapshotStore(Path(tmp.name).resolve())
        self.young = self.store.create(b'young', {}, NOW)
        self.old = self.store.create(b'old', {}, NOW - SNAPSHOT_TTL)
        self.ids = {self.young['snapshot_id'], self.old['snapshot_id']}

    def test_true_deletes_immediately_with_exact_material_query(self):
        query = Mock(return_value=True)
        self.assertEqual(self.store.gc(NOW, revocation_query=query), (2, []))
        self.assertEqual({c.args[0] for c in query.call_args_list}, self.ids)
        for call in query.call_args_list:
            meta = self.young if call.args[0] == self.young['snapshot_id'] else self.old
            self.assertEqual(call.args[1], snapshot_material(meta))
        self.assertFalse(any(self.store.exists(sid) for sid in self.ids))

    def test_false_uses_original_expiry_policy(self):
        self.assertEqual(self.store.gc(NOW, revocation_query=lambda sid, ref=None: False), (1, []))
        self.assertTrue(self.store.exists(self.young['snapshot_id']))
        self.assertFalse(self.store.exists(self.old['snapshot_id']))

    def test_revoked_id_is_deleted_even_when_metadata_has_no_material_identity(self):
        self.store.write_json(self.young['snapshot_id'], 'meta.json', {})
        query = Mock(return_value=True)
        self.assertEqual(self.store.gc(NOW, revocation_query=query), (2, []))
        query.assert_any_call(self.young['snapshot_id'], None)

    def test_none_keeps_even_expired_and_reports_failure(self):
        self.assert_retained(Mock(return_value=None), 'revocation_unknown')

    def test_exception_keeps_even_expired_and_reports_failure(self):
        self.assert_retained(Mock(side_effect=OSError('unreadable state')), 'revocation_query_OSError')

    def test_truthy_nonboolean_is_also_unknown(self):
        self.assert_retained(Mock(return_value=1), 'revocation_unknown')

    def assert_retained(self, query, reason):
        deleted, failed = self.store.gc(NOW, revocation_query=query)
        self.assertEqual(deleted, 0)
        self.assertEqual(set(failed), {sid + ': ' + reason for sid in self.ids})
        self.assertTrue(all(self.store.exists(sid) for sid in self.ids))

    def test_missing_dependency_keeps_unexpired_and_reports_gap(self):
        deleted, failed = self.store.gc(NOW, revocation_query=None)
        self.assertEqual(deleted, 1)
        self.assertTrue(self.store.exists(self.young['snapshot_id']))
        self.assertFalse(self.store.exists(self.old['snapshot_id']))
        self.assertEqual(set(failed), {sid + ': revocation_query_missing' for sid in self.ids})

    def test_service_forwards_query_and_unknown_degrades_health(self):
        core = Mock()
        query = Mock(return_value=None)
        service = ShareIntake(self.store, b'x'*32, 'https://fixture.invalid', core,
                              now=lambda: NOW, revocation_query=query)
        result = service.gc()
        self.assertEqual(result['deleted'], 0)
        self.assertEqual(len(result['failed']), 2)
        self.assertEqual(core.report_health.call_args.args[0][0]['health'], 'degraded')
        self.assertEqual(query.call_count, 2)

    def test_canonical_receipts_outside_snapshots_survive_gc(self):
        receipts = self.store.root.parent / 'receipts'; receipts.mkdir()
        row = receipts / 'intent.json'; row.write_text('{"status":"unknown"}')
        self.store.gc(NOW + timedelta(days=1), revocation_query=lambda sid, ref=None: True)
        self.assertEqual(row.read_text(), '{"status":"unknown"}')
