"""Real watcher fences and local Core durability, with synthetic Gmail only."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adapters.google_sources import gmail, watch
from adapters.google_sources.tests.test_mail_safety import NOW, Api, message
from adapters.gcal_projection.google import GoogleNotFound
from assisthub_core import contracts
from assisthub_core.core_protocol import CoreUnavailable
from assisthub_core.store import Store


class Gmail(Api):
    def fetch(self, url, query=None):
        if url.endswith('/profile'):
            return {'historyId': '200', 'emailAddress': 'fixture@example.invalid'}
        if url.endswith('/threads'):
            return {}
        return super().fetch(url, query)


class Core:
    def __init__(self, store):
        self.store, self.calls, self.receipts = store, [], []
        self.bad = None

    def ingest(self, envelope):
        self.calls.append(copy.deepcopy(envelope))
        receipt = self.store.ingest(envelope)
        self.receipts.append(receipt)
        # Lose/corrupt the ACK after the actual durable commit.
        if self.bad is not None and len(self.calls) == 2:
            return self.bad(receipt)
        return receipt


class WatchReceiptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.addCleanup(self.store.close)
        self.core = Core(self.store)
        self.api = Gmail(message('m1', 'notice'), message('m2', 'notice'))
        self.path = self.root / 'state.json'
        self.w = self.watcher()
        with self.w.writer_fence() as locks:
            self.w.state.history_id = '100'
            self.w.state.save(token=locks[self.w.state_checkpoints.root])

    def watcher(self):
        return watch.Watcher(self.api, self.core, watch.State(self.path), now=lambda: NOW,
                             account='fixture@example.invalid')

    def test_store_checks_receipt_shape_status_and_identity(self):
        envelope = gmail.email_envelope(message('m', 'notice'), NOW.isoformat(),
                                       account_ref='fixture@example.invalid')
        good = self.store.ingest(envelope)
        invalid = [None, [], {}, {'status': 'accepted'},
                   dict(good, status='rejected', receipt_id=None),
                   dict(good, receipt_id=''), dict(good, receipt_id=42),
                   dict(good, recorded_at=None), dict(good, detail=[]),
                   dict(good, idempotency_key='other-account'),
                   dict(good, content_hash='0' * 64)]
        for receipt in invalid:
            with self.subTest(receipt=receipt), self.w.writer_fence() as locks:
                with patch.object(self.core, 'ingest', return_value=receipt):
                    with self.assertRaises(CoreUnavailable):
                        self.w._store([envelope], locks=locks)
        for status in contracts.SPOOL_RELEASABLE:
            with self.subTest(status=status), self.w.writer_fence() as locks:
                with patch.object(self.core, 'ingest', return_value=dict(good, status=status)):
                    self.w._store([envelope], locks=locks)
        # CoreClient validates before returning, so malformed wire ACKs can
        # arrive here as a contract exception rather than as a raw object.
        with self.w.writer_fence() as locks:
            with patch.object(self.core, 'ingest', side_effect=contracts.ContractError('bad wire receipt')):
                with self.assertRaises(CoreUnavailable):
                    self.w._store([envelope], locks=locks)

    def test_full_sync_failure_keeps_cursor_and_durable_metadata_then_duplicate_retry(self):
        self.core.bad = lambda receipt: dict(receipt, status='rejected', receipt_id=None)
        with self.assertRaises(CoreUnavailable):
            self.w.full_sync()
        self.assertEqual(self.w.state.history_id, '100')
        self.assertEqual(watch.State(self.path).history_id, '100')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0], 2)
        first = copy.deepcopy(self.core.calls)
        self.core.bad = None
        self.assertEqual(self.w.full_sync(), {'full_sync': True})
        self.assertEqual(self.w.state.history_id, '200')
        self.assertEqual([e['idempotency_key'] for e in first],
                         [e['idempotency_key'] for e in self.core.calls[2:]])
        self.assertEqual([r['status'] for r in self.core.receipts],
                         ['accepted', 'accepted', 'duplicate', 'duplicate'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0], 2)

    def test_tick_failed_expired_history_fallback_retains_checkpoint_and_unknown_stage(self):
        # A full sync reached through expired incremental history must preserve 100.
        def expired():
            raise GoogleNotFound(404, 'expired synthetic history')
        self.w._changed_ids = expired
        stage = self.w.checkpoints.root / 'unresolved.unknown.json'
        stage.parent.mkdir(parents=True, exist_ok=True)
        stage.write_text('{"outcome":"UNKNOWN","request_key":"original"}')
        original_stage = stage.read_bytes()
        original_state = self.path.read_bytes()
        self.core.bad = lambda receipt: dict(receipt, idempotency_key='wrong-account')
        with self.assertRaises(CoreUnavailable):
            self.w.tick()
        self.assertEqual(self.w.state.history_id, '100')
        self.assertEqual(self.path.read_bytes(), original_state)
        self.assertEqual(stage.read_bytes(), original_stage)
        self.core.bad = None
        restored = self.watcher()
        restored._changed_ids = expired
        self.assertEqual(restored.tick(), {'full_sync': True})
        self.assertEqual(watch.State(self.path).history_id, '200')
        self.assertEqual(stage.read_bytes(), original_stage)
        self.assertEqual([r['status'] for r in self.core.receipts],
                         ['accepted', 'accepted', 'duplicate', 'duplicate'])

    def test_incremental_bad_ack_does_not_advance_persisted_cursor(self):
        self.core.bad = lambda receipt: None
        before = self.path.read_bytes()
        with self.assertRaises(CoreUnavailable):
            self.w.tick()
        self.assertEqual(self.w.state.history_id, '100')
        self.assertEqual(self.path.read_bytes(), before)
        self.core.bad = None
        self.w.tick()
        self.assertEqual(watch.State(self.path).history_id, '2')

    def test_real_core_rejected_missing_blob_preserves_partial_commit(self):
        envelopes = gmail.read(self.api, NOW.isoformat(), account_ref='fixture@example.invalid')
        envelopes[1]['blob_refs'] = [{'sha256': '0' * 64, 'media_type': 'text/plain', 'bytes': 1}]
        with patch.object(gmail, 'read', return_value=envelopes):
            with self.assertRaises(CoreUnavailable):
                self.w.full_sync()
        self.assertEqual([r['status'] for r in self.core.receipts], ['accepted', 'rejected'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0], 1)
        self.assertEqual(self.w.state.history_id, '100')
        self.assertEqual(watch.State(self.path).history_id, '100')

    def test_lost_ack_after_commit_retries_only_metadata_with_same_identity(self):
        def lose_ack(receipt):
            raise CoreUnavailable('synthetic connection lost after commit')
        self.core.bad = lose_ack
        with self.assertRaises(CoreUnavailable):
            self.w.full_sync()
        self.assertEqual(self.w.state.history_id, '100')
        original = copy.deepcopy(self.core.calls)
        self.core.bad = None
        self.assertEqual(self.watcher().full_sync(), {'full_sync': True})
        self.assertEqual(self.core.calls[2:], original)
        self.assertEqual([r['status'] for r in self.core.receipts],
                         ['accepted', 'accepted', 'duplicate', 'duplicate'])

    def test_tick_failure_before_state_checkpoint_restarts_with_duplicate_ack(self):
        self.w.state.history_id = None
        self.w.state.save()
        before = self.path.read_bytes()
        with patch.object(self.w.state, 'save', side_effect=OSError('synthetic checkpoint failure')):
            with self.assertRaises(OSError):
                self.w.tick()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.watcher().tick(), {'full_sync': True})
        self.assertEqual(watch.State(self.path).history_id, '200')
        self.assertEqual([r['status'] for r in self.core.receipts],
                         ['accepted', 'accepted', 'duplicate', 'duplicate'])
