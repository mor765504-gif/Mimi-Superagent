import copy
import importlib
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.store import Store, open_reader
from adapters.spool.spool import FileSpool
from adapters.moodle_gateway.tests.fakes import REF, NOW, result, evidence, bundle


class CoreGatewayTests(unittest.TestCase):
    def setUp(self):
        self.logic = importlib.import_module('assisthub_core.tools.moodle_gateway')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name)/'core.db', Path(self.tmp.name)/'blobs')
        self.addCleanup(self.store.close)
        self.reader = open_reader(self.store.db_path)
        self.addCleanup(self.reader.close)

    def envelope(self, text='synthetic new', at=NOW, attempt='0002'):
        return self.logic.gateway_envelopes(result({'object_ref': REF, 'text': text}), observed_at=at, attempt_id=attempt)[0]

    def count(self):
        return self.reader.execute('SELECT COUNT(*) FROM source_events').fetchone()[0]

    def test_exact_snapshot_replay_duplicate(self):
        e = self.envelope()
        contracts.validate_envelope(e)
        self.assertEqual(self.store.ingest(e)['status'], 'accepted')
        self.assertEqual(self.store.ingest(copy.deepcopy(e))['status'], 'duplicate')
        self.assertEqual(self.count(), 1)

    def test_same_snapshot_across_attempts_must_duplicate(self):
        # Existing Core hashes all payload fields: I0 must resolve cross-attempt dedupe.
        e = self.envelope()
        e2 = self.envelope(at='2026-10-03T00:01:00Z', attempt='0003')
        self.assertEqual(self.store.ingest(e)['status'], 'accepted')
        self.assertEqual(self.store.ingest(e2)['status'], 'duplicate',
                         'Required gate: frozen Core includes observation/attempt metadata in hash')
        self.assertEqual(e['payload']['snapshot_hash'], e2['payload']['snapshot_hash'])

    def test_old_attempt_late_read_fence(self):
        new = self.envelope('new', '2026-10-03T00:01:00Z', '0002')
        old = self.envelope('old', '2026-10-03T00:00:00Z', '0001')
        self.assertEqual(self.store.ingest(new)['status'], 'accepted')
        self.assertEqual(self.store.ingest(old)['status'], 'conflict')
        latest = self.logic.latest_object(self.reader, new['idempotency_key'])
        self.assertEqual(latest['payload']['content']['text'], 'new')
        self.assertEqual(latest['version'], 1)

    def test_attempt_tie_fence(self):
        first = self.envelope('new', NOW, '10')
        self.store.ingest(first)
        self.store.ingest(self.envelope('old', NOW, '2'))
        self.assertEqual(self.logic.latest_object(self.reader, first['idempotency_key'])['payload']['content']['text'], 'new')

    def test_spool_replay_after_core_failure(self):
        spool = FileSpool(Path(self.tmp.name)/'spool', 'moodle')
        spool.append(self.envelope())
        second = self.logic.gateway_envelopes(
            result({'object_ref': dict(REF, object_id=3002), 'text': 'second'}),
            observed_at=NOW, attempt_id='0002')[0]
        spool.append(second)
        def offline(e):
            raise ConnectionError('synthetic down')
        self.assertEqual(spool.drain(offline), 0)
        self.assertEqual(spool.status()['queued'], 2)
        receipts = []
        def submit(e):
            r = self.store.ingest(e); receipts.append(r['status']); return r
        self.assertEqual(spool.drain(submit), 2)
        self.assertEqual(receipts, ['accepted', 'accepted'])
        self.assertEqual(spool.drain(submit), 0)
        self.assertEqual(self.count(), 2)

    def test_original_blob_adopt_and_missing_rejected(self):
        data = b'synthetic original'
        ref = self.store.put_blob(data, 'application/pdf')
        ev = evidence(ref['sha256'], 'blob:'+ref['sha256'])
        ev['size'] = ref['bytes']  # internal adopted representation, not G0 EvidenceRef
        refs = self.logic.blob_refs_for([ev])
        self.assertEqual(refs, [ref])
        e = self.envelope(); e['blob_refs'] = refs
        self.assertEqual(self.store.ingest(e)['status'], 'accepted')
        self.assertEqual(hashlib.sha256((Path(self.store.blob_dir)/ref['sha256']).read_bytes()).hexdigest(), ref['sha256'])
        missing = dict(e, blob_refs=[dict(ref, sha256='0'*64)])
        r = self.store.ingest(missing)
        self.assertEqual(r['status'], 'rejected')
        self.assertIn('missing blob_ref', r['detail'])

    def test_old_assignment_and_task_unchanged(self):
        old = contracts.make_envelope('moodle', '5713895', 'assignment',
                {'title': 'Synthetic legacy', 'submission_status': 'No submissions'}, NOW)
        self.store.ingest(old)
        self.store.command('sync_source_tasks', {})
        before = [tuple(r) for r in self.reader.execute('SELECT request_key,status FROM tasks')]
        self.assertTrue(before[0][0].startswith('moodle-assignment:'))
        self.store.ingest(self.envelope())
        self.store.command('sync_source_tasks', {})
        self.assertEqual(before, [tuple(r) for r in self.reader.execute('SELECT request_key,status FROM tasks')])
        row = self.reader.execute('SELECT version FROM source_events WHERE kind=\'assignment\'').fetchone()
        self.assertEqual(row[0], 1)

    def test_namespaces_and_new_kinds(self):
        e = self.envelope()
        ref = dict(REF, kind='course_module')
        other = self.logic.gateway_envelopes(result({'object_ref': ref}), observed_at=NOW, attempt_id='1')[0]
        self.assertNotEqual(e['source_event_id'], other['source_event_id'])
        self.assertNotEqual(e['kind'], 'assignment')
        for data, kind in (({'catalog': [], 'catalog_ref': dict(REF, kind='catalog', object_id='scope:synthetic')}, 'moodle_catalog'),
                           ({'bundle': bundle()}, 'moodle_bundle')):
            self.assertEqual(self.logic.gateway_envelopes(result(data), observed_at=NOW, attempt_id='1')[0]['kind'], kind)

    def test_core_module_has_no_adapter_or_store_import(self):
        import inspect
        source = inspect.getsource(self.logic)
        self.assertNotIn('from adapters', source)
        self.assertNotIn('import adapters', source)
        self.assertNotIn('from .store', source)

    def test_snapshot_identity_covers_evidence_bytes_excludes_capture_time(self):
        first = result({'object_ref': REF, 'text': 'same'})
        first['evidence'] = [evidence('a'*64)]
        second = copy.deepcopy(first)
        second['evidence'][0]['fetched_at'] = '2026-10-03T00:01:00Z'
        second['evidence'][0]['blob_ref'] = 'staging:second-attempt'
        a = self.logic.gateway_envelopes(first, observed_at=NOW, attempt_id='1')[0]
        b = self.logic.gateway_envelopes(second, observed_at='2026-10-03T00:01:00Z', attempt_id='2')[0]
        self.assertEqual(a['payload']['snapshot_hash'], b['payload']['snapshot_hash'])
        second['evidence'][0]['sha256'] = 'b'*64
        c = self.logic.gateway_envelopes(second, observed_at=NOW, attempt_id='3')[0]
        self.assertNotEqual(a['payload']['snapshot_hash'], c['payload']['snapshot_hash'])
