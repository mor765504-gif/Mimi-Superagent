"""U16 real Core connection + isolated registry / append-only event fixtures."""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from engineering.parallel_control.ui26_org_actual import OrgActual, FileObservations, DomainError, iso, version

NOW = datetime(2026, 10, 26, tzinfo=timezone.utc)
IDENTITY = {'authenticated': True, 'principal': 'owner', 'allowed_seats': ['root', 'lead', 'worker']}
REGISTRY = {'metadata': {'preserve': 'all unrelated fields'}, 'seats': [
    {'id': 'root', 'name': 'Owner', 'parent': None, 'layer': 'apex', 'status': 'active'},
    {'id': 'lead', 'name': 'Lead', 'parent': 'root', 'layer': 'middle', 'status': 'active'},
    {'id': 'worker', 'name': 'Worker', 'parent': 'root', 'layer': 'core', 'status': 'active', 'called_via': []}]}
PROPOSAL = {'proposal_id': 'caller-worker', 'kind': '调整入口', 'seat_id': 'worker', 'text': 'Evidence-based caller adjustment',
            'operations': [{'op': 'add_caller', 'seat_id': 'worker', 'caller_seat_id': 'lead'}], 'evidence_refs': ['events:1']}


def event(call_id, when=NOW-timedelta(days=1), **extra):
    return dict({'event_id': 'e-' + call_id, 'call_id': call_id, 'run_id': 'r1', 'occurred_at': iso(when),
                 'caller_seat_id': 'lead', 'seat_id': 'worker'}, **extra)


class OrgActualTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='u16-org-')
        self.root = Path(self.temp.name)
        self.registry = self.root/'organization.json'
        self.registry.write_text(json.dumps(REGISTRY, ensure_ascii=False))
        self.log = self.root/'calls.jsonl'
        self.log.write_text('')
        self.coverage = self.root/'coverage.json'
        self.coverage.write_text(json.dumps({'source_id': 'events', 'synced_at': iso(NOW), 'evidence_ref': 'sync:1',
            'intervals': [{'start': iso(NOW-timedelta(days=10)), 'end': iso(NOW), 'evidence_ref': 'scan:1'}]}))
        self.db = sqlite3.connect(self.root/'core.sqlite')
        sql = Path(__file__).resolve().parents[1]/'assisthub_core/ui26_schema_org_actual.sql'
        self.db.executescript(sql.read_text())
        self.service = self.make_service()
        self.service.publish([PROPOSAL])

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def make_service(self):
        return OrgActual(self.db, self.registry,
            FileObservations(self.log, source_id='events', coverage_path=self.coverage),
            readers=['reader'], writers=['owner'], source_id='formal', clock=lambda: NOW)

    def log_events(self, events):
        self.log.write_text(''.join(json.dumps(e)+'\n' for e in events))

    def snapshot(self):
        return self.service.call('snapshot', {}, IDENTITY)

    def decide(self, choice='accept', key=None, snapshot=None, pid=PROPOSAL['proposal_id']):
        snapshot = snapshot or self.snapshot()
        proposal = next(p for p in snapshot['proposals'] if p['proposal_id'] == pid)
        return self.service.call('decide', {'proposal_id': pid, 'choice': choice,
            'expected_version': proposal['revision'], 'expected_registry_version': snapshot['registry_version'],
            'request_key': key or choice+str(proposal['revision'])}, IDENTITY)

    def test_window_dedupe_partial_coverage_and_temporary_attribution(self):
        start = NOW-timedelta(days=30)
        self.log_events([event('before', start-timedelta(microseconds=1)), event('lower', start),
                         event('end', NOW), event('dup'), event('dup'),
                         event('temp', seat_id='temporary-17', spawned_by='worker', kind='temporary'),
                         event('unknown', seat_id='unknown')])
        history = self.snapshot()['history']
        self.assertEqual(history['counts'][0]['count'], 3)
        self.assertEqual(len(history['unassigned']), 1)
        self.assertEqual(len(history['excluded']), 2)
        self.assertEqual(history['coverage']['status'], 'partial')
        self.assertAlmostEqual(history['coverage']['ratio'], 1/3)
        self.assertEqual(history['coverage']['synced_at'], iso(NOW))
        self.assertEqual(history['counts'][0]['evidence'][2]['run_id'], 'r1')
        self.assertEqual(history['counts'][0]['evidence'][2]['attributed_seat_id'], 'worker')

    def test_completed_run_counter_is_counted_only_inside_known_interval(self):
        record = {'run_id': 'finished', 'seat': 'temp-1', 'spawned_by': 'worker', 'kind': 'temporary',
                  'caller_seat_id': 'lead', 'started': iso(NOW-timedelta(days=2)),
                  'ended': iso(NOW-timedelta(days=1)), 'calls': 7}
        self.log_events([record, record])
        h = self.snapshot()['history']
        self.assertEqual(h['counts'][0]['count'], 7)
        evidence = h['counts'][0]['evidence'][0]
        self.assertEqual(evidence['temporal_basis'], 'completed_run_interval')
        self.assertIsNone(evidence['occurred_at'])
        self.assertEqual(evidence['attributed_seat_id'], 'worker')

    def test_run_total_and_atomic_details_never_double_count(self):
        row = {'run_id': 'r1', 'seat': 'worker', 'caller_seat_id': 'lead',
               'started': iso(NOW-timedelta(days=2)), 'ended': iso(NOW-timedelta(hours=12)), 'calls': 7}
        self.log_events([row, event('one'), event('two')])
        h = self.snapshot()['history']
        self.assertEqual(h['counts'][0]['count'], 7)
        self.assertEqual(len(h['counts'][0]['evidence'][0]['detail_evidence']), 2)

    def test_missing_caller_keeps_stable_seat_count_without_invented_edge(self):
        self.log_events([{'run_id': 'scalar', 'seat': 'temp-1', 'spawned_by': 'worker', 'kind': 'temporary',
                          'started': iso(NOW-timedelta(days=2)), 'ended': iso(NOW-timedelta(days=1)), 'calls': 7}])
        h = self.snapshot()['history']
        self.assertEqual(h['seat_totals'], [{'seat_id': 'worker', 'count': 7}])
        self.assertEqual(h['counts'], [])
        self.assertEqual(h['unassigned'][0]['unassigned_reason'], 'caller_unknown')

    def test_atomic_extra_interval_fields_do_not_bypass_window(self):
        outside = event('outside', NOW+timedelta(days=1), interval_start=iso(NOW-timedelta(days=1)),
                        interval_end=iso(NOW), count=999)
        self.log_events([outside])
        h = self.snapshot()['history']
        self.assertEqual(h['seat_totals'], [])
        self.assertEqual(len(h['excluded']), 1)

    def test_actual_yaml_registry_accept_and_exact_undo(self):
        import yaml
        self.registry.write_text(yaml.safe_dump(REGISTRY, allow_unicode=True))
        original = self.registry.read_bytes()
        accepted = self.decide()
        self.assertEqual(accepted['seats'][2]['called_via'], ['lead'])
        self.decide('undo')
        self.assertEqual(self.registry.read_bytes(), original)

    def test_duplicate_conflicting_identity_fails(self):
        self.log_events([event('dup'), event('dup', seat_id='lead')])
        with self.assertRaises(DomainError) as cm:
            self.snapshot()
        self.assertEqual(cm.exception.code, 'CALL_IDENTITY_CONFLICT')

    def test_running_snapshot_not_history_and_scalar_counter_not_fabricated(self):
        self.log_events([{'run_id': 'active1', 'seat': 'temporary', 'spawned_by': 'worker', 'kind': 'temporary',
                          'started': iso(NOW-timedelta(minutes=2)), 'ended': None, 'calls': 98}])
        h = self.snapshot()['history']
        self.assertEqual(h['counts'], [])
        self.assertEqual(h['current']['runs'][0]['run_id'], 'active1')
        self.assertEqual(h['diagnostics'][0]['reason'], 'untimed_scalar_calls_not_counted')
        self.assertFalse(h['coverage']['complete'])

    def test_coverage_union_gaps_and_missing_manifest(self):
        data = json.loads(self.coverage.read_text())
        data['intervals'] += [{'start': iso(NOW-timedelta(days=15)), 'end': iso(NOW-timedelta(days=5)), 'evidence_ref': 'overlap'},
                              {'start': iso(NOW-timedelta(days=30)), 'end': iso(NOW-timedelta(days=20)), 'evidence_ref': 'gap'}]
        self.coverage.write_text(json.dumps(data))
        h = self.snapshot()['history']
        self.assertAlmostEqual(h['coverage']['ratio'], 25/30)
        self.service.observations.coverage_path = None
        self.assertIsNone(self.snapshot()['history']['coverage']['ratio'])

    def test_accept_refresh_reopen_and_versioned_undo(self):
        initial = self.registry.read_bytes()
        accepted = self.decide()
        self.assertEqual(json.loads(self.registry.read_text())['seats'][2]['called_via'], ['lead'])
        self.assertNotEqual(accepted['registry_version'], version(initial))
        self.assertEqual(accepted['receipt']['after_version'], accepted['registry_version'])
        self.db.close()
        self.db = sqlite3.connect(self.root/'core.sqlite')
        self.service = self.make_service()
        reread = self.snapshot()
        self.assertEqual(reread['proposals'][0]['status'], 'accepted')
        self.assertEqual(reread['proposals'][0]['revision'], 1)
        undone = self.decide('undo')
        self.assertEqual(self.registry.read_bytes(), initial)
        self.assertEqual(undone['receipt']['correction_of'], accepted['receipt']['decision_ref'])
        self.assertEqual(undone['proposals'][0]['revision'], 2)
        self.assertEqual(undone['proposals'][0]['status'], 'open')
        self.assertEqual(len(undone['decisions']), 2)

    def test_reject_and_undo_do_not_mutate(self):
        raw = self.registry.read_bytes()
        self.assertFalse(self.decide('reject')['receipt']['mutated'])
        self.assertEqual(raw, self.registry.read_bytes())
        undone = self.decide('undo')
        self.assertFalse(undone['receipt']['mutated'])
        self.assertEqual(undone['proposals'][0]['status'], 'open')

    def test_create_seat_and_undo_real_registry(self):
        proposal = {'proposal_id': 'create1', 'kind': '设新岗位', 'text': 'Set approved role',
            'operations': [{'op': 'create_seat', 'seat': {'id': 'transcribe', 'name': '转写', 'parent': 'lead',
                                                       'layer': 'core', 'status': 'active', 'entry': None}}]}
        self.service.publish([proposal])
        self.decide(pid='create1')
        self.assertEqual(json.loads(self.registry.read_text())['seats'][-1]['id'], 'transcribe')
        self.decide('undo', pid='create1')
        self.assertEqual(json.loads(self.registry.read_text()), REGISTRY)

    def test_stale_and_external_edit_never_overwritten(self):
        snapshot = self.snapshot()
        self.decide()
        with self.assertRaises(DomainError) as cm:
            self.decide('reject', snapshot=snapshot)
        self.assertEqual(cm.exception.code, 'VERSION_CONFLICT')
        changed = json.loads(self.registry.read_text())
        changed['metadata']['new'] = 'someone else'
        self.registry.write_text(json.dumps(changed))
        with self.assertRaises(DomainError) as cm:
            self.decide('undo')
        self.assertEqual(cm.exception.code, 'RESTORE_CONFLICT')
        self.assertEqual(json.loads(self.registry.read_text()), changed)
        self.assertEqual(len(self.snapshot()['decisions']), 1)

    def test_request_key_replay_and_payload_binding(self):
        initial = self.snapshot()
        first = self.decide(key='same', snapshot=initial)
        second = self.decide(key='same', snapshot=initial)
        self.assertEqual(first['receipt'], second['receipt'])
        with self.assertRaises(DomainError) as cm:
            self.decide('reject', key='same', snapshot=initial)
        self.assertEqual(cm.exception.code, 'REQUEST_KEY_CONFLICT')
        self.assertEqual(len(self.snapshot()['decisions']), 1)

    def test_host_identity_and_read_only_permission(self):
        for identity, code in [({'principal': 'owner'}, 'AUTH_REQUIRED'),
                               ({'authenticated': True, 'principal': 'intruder'}, 'ORG_ACCESS_DENIED')]:
            with self.assertRaises(DomainError) as cm:
                self.service.call('snapshot', {}, identity)
            self.assertEqual(cm.exception.code, code)
        snapshot = self.service.call('snapshot', {}, {'authenticated': True, 'principal': 'reader'})
        self.assertTrue(snapshot['seats'])
        with self.assertRaises(DomainError) as cm:
            self.service.call('decide', {}, {'authenticated': True, 'principal': 'reader'})
        self.assertEqual(cm.exception.status, 403)

    def test_interrupted_write_recovers_after_restart(self):
        original = self.service._finish
        self.service._finish = lambda *args: (_ for _ in ()).throw(RuntimeError('crash after file write'))
        with self.assertRaisesRegex(RuntimeError, 'crash'):
            self.decide()
        self.assertEqual(json.loads(self.registry.read_text())['seats'][2]['called_via'], ['lead'])
        self.service = self.make_service()
        self.assertEqual(self.snapshot()['proposals'][0]['status'], 'accepted')
        self.assertEqual(self.db.execute('SELECT state FROM ui26_org_decisions').fetchone()[0], 'committed')

    def test_prepared_before_replace_resumes_and_keeps_unrelated_edits(self):
        self.service._write = lambda *args: (_ for _ in ()).throw(OSError('crash before replace'))
        with self.assertRaises(OSError):
            self.decide()
        self.service = self.make_service()
        self.assertEqual(self.snapshot()['proposals'][0]['status'], 'accepted')
        # Another prepared decision with unrelated registry changes is preserved.
        self.service._write = lambda *args: (_ for _ in ()).throw(OSError('before undo'))
        with self.assertRaises(OSError):
            self.decide('undo')
        changed = json.loads(self.registry.read_text())
        changed['metadata']['external'] = 'preserved'
        self.registry.write_text(json.dumps(changed))
        self.service = self.make_service()
        snap = self.snapshot()
        self.assertEqual(snap['decisions'][-1]['state'], 'conflict')
        self.assertEqual(json.loads(self.registry.read_text()), changed)

    def test_info_acknowledgement_and_immutable_proposals(self):
        self.service.publish([{'proposal_id': 'info', 'text': 'Low-frequency role remains useful', 'kind': '不用动', 'operations': []}])
        self.assertEqual(self.decide(pid='info')['proposals'][-1]['status'], 'acknowledged')
        changed = copy.deepcopy(PROPOSAL)
        changed['text'] = 'different'
        with self.assertRaises(DomainError) as cm:
            self.service.publish([changed])
        self.assertEqual(cm.exception.code, 'PROPOSAL_IMMUTABLE')

if __name__ == '__main__':
    unittest.main()
