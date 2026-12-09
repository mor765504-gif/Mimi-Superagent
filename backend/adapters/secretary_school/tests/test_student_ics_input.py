"""Focused ICS intake checks; real AF_UNIX classes are host-only commands.

InProcessTests deliberately tests Store/readback without socket transport. It is
not evidence for HostSocketTests or the separately owned installed E gate.
"""
import asyncio
import copy
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from assisthub_core.store import Store
from assisthub_core.core_protocol import CoreUnavailable
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.secretary_school.runtime import SchoolBroker
from adapters.secretary_school.tests.trusted_probe_fixture import system_probe_command


def calendar(*events):
    return 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\n'+''.join(
        'BEGIN:VEVENT\r\n'+event+'\r\nEND:VEVENT\r\n' for event in events)+'END:VCALENDAR\r\n'


def master(sequence=1, extra=''):
    return ('UID:lecture\r\nSEQUENCE:'+str(sequence)+'\r\nDTSTAMP:20261001T000000Z\r\n'
            'DTSTART:20261007T040000Z\r\nDTEND:20261007T050000Z\r\n'
            'RRULE:FREQ=DAILY;COUNT=2\r\nSUMMARY:Lecture'+extra)


def exception(sequence=3, cancel=False):
    return ('UID:lecture\r\nRECURRENCE-ID:20261008T040000Z\r\nSEQUENCE:'+str(sequence)+
            '\r\nDTSTAMP:20261001T000000Z\r\n'+('STATUS:CANCELLED' if cancel else
            'DTSTART:20261008T060000Z\r\nDTEND:20261008T070000Z'))


class InProcessClient:
    """Explicit lowest verification layer, not a replacement socket gate."""
    def __init__(self, store): self.store=store
    def ingest(self, envelope): return self.store.ingest(envelope)


class InputFixture:
    def setUp(self):
        from adapters.secretary_school.service import StudentInputConsumer
        from adapters.secretary_school.core_runtime import load_student_input_bindings
        self.tmp=tempfile.TemporaryDirectory(prefix='b07-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.root.chmod(0o700)
        home=self.root/'home';home.mkdir(mode=0o700)
        environment=patch.dict(os.environ,{'HOME':str(home)},clear=True)
        environment.start();self.addCleanup(environment.stop)
        self.file=self.root/'input.ics';self.write_ics(calendar(master()))
        self.mapping=self.root/'inputs.json'
        self.binding=dict(kind='ics',principal=dict(sender='owner',chat='chat',profile='secretary-school'),
            school=dict(site_ref='site',account_ref='account',term_ref='T2',course_ref=41,cohort_ref='B'),
            file=str(self.file),window_start='2026-10-07',window_end='2026-10-12',timezone_ref='UTC',
            checkpoint_dir=str(self.root/'cp'))
        self.bindings={'school':self.binding};self.save_bindings()
        self.config=dict(owner='owner',chat='chat',student_inputs_file=str(self.mapping),
            core=dict(socket=str(self.root/'c.sock'),host_socket=str(self.root/'h.sock')))
        self.signer=TurnSigner(b'i'*32,owner='owner',chat='chat')
        self.verifier=TurnVerifier(b'i'*32,owner='owner',chat='chat')
        self.setup_core()
        self.consumer=StudentInputConsumer(self.store,
            bindings_loader=lambda:load_student_input_bindings(self.config),
            verifier=self.verifier,client=self.core_client)
        # Explicit trusted empty declaration for this freshly created fixture;
        # production cannot infer this declaration from directory/DB census.
        self.consumer.bootstrap_migration(dict(assurance='PROVEN',
            basis=dict(kind='trusted_install_empty',reference='isolated-new-fixture',cutoff='2026-10-18'),
            required={},sources=[]))
        self.broker=SchoolBroker(self.store,self.verifier,provider_env={},spool_dir=self.root/'usage',
            student_inputs=self.consumer)
        self.setup_broker()

    def setup_core(self):
        self.store=Store(self.root/'core.db',self.root/'blobs');self.addCleanup(lambda:self.store.close())
        self.core_client=InProcessClient(self.store)

    def setup_broker(self): pass

    def write_ics(self, text):
        self.file.write_text(text);self.file.chmod(0o600)

    def save_bindings(self):
        self.mapping.write_text(json.dumps(dict(version=1,bindings=self.bindings)))
        self.mapping.chmod(0o600)

    def event(self, event_id='first', selector='school'):
        return dict(sender='owner',chat='chat',profile='secretary-school',event_id=event_id,
                    text='student input ics '+selector)

    def call(self, event_id='first', selector='school', credential=None):
        event=self.event(event_id,selector);args={'input_selector':selector}
        return asyncio.run(self.broker.call('import_student_ics',args,
            credential or self.signer.issue(event,'import_student_ics',args)))

    def counts(self):
        with self.store._lock:
            return tuple(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
                for table in ('source_events','receipts','tasks','events','cases'))

    def rows(self):
        with self.store._lock:
            return [dict(r) for r in self.store.conn.execute('SELECT * FROM source_event_latest ORDER BY idempotency_key')]

    def assert_receipts(self, result):
        from adapters.secretary_school.broker import _validate_student_input_response
        _validate_student_input_response(result)
        for receipt in result['data']['receipts']:
            with self.store._lock:
                row=self.store.conn.execute('SELECT e.*,r.status AS receipt_status FROM receipts r '
                    'JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',(receipt['receipt_id'],)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual((row['idempotency_key'],row['content_hash'],row['receipt_status']),
                (receipt['idempotency_key'],receipt['content_hash'],receipt['status']))
            observation=json.loads(row['payload_json'])['school_observation']
            self.assertEqual({k:observation['ref'][k] for k in self.binding['school']},self.binding['school'])
            self.assertFalse(observation['data']['official_compliance'])


class ConsumerAssertions:
    def test_update_cancel_replay_readback(self):
        first=self.call();self.assertEqual(first['status'],'ok',first)
        self.assertEqual(self.counts(),(2,2,0,0,0));self.assert_receipts(first)
        keys=[r['idempotency_key'] for r in self.rows()]
        self.write_ics(calendar(master(2),exception()))
        self.assert_receipts(self.call('update'))
        self.assertEqual([r['version'] for r in self.rows()],[2,2])
        before=self.counts();rows=self.rows()
        self.assertEqual(self.call(),first)
        self.assertEqual(self.call('unchanged')['data']['unchanged'],2)
        self.assertEqual(self.counts(),before);self.assertEqual(self.rows(),rows)
        self.write_ics(calendar(master(2),exception(4,cancel=True)))
        self.assert_receipts(self.call('cancel'))
        self.assertEqual([r['idempotency_key'] for r in self.rows()],keys)
        self.assertEqual([r['version'] for r in self.rows()],[2,3])
        self.assertEqual(json.loads(self.rows()[1]['payload_json'])['school_observation']['data']['status'],'cancelled')
        self.assertEqual(self.counts(),(5,5,0,0,0))
        before=self.counts();self.write_ics(calendar())
        self.assertEqual(self.call('absence')['status'],'empty');self.assertEqual(self.counts(),before)
        self.assertEqual(self.call(),first);self.assertEqual(self.counts(),before)

    def test_stale_equal_conflict_and_master_exception_vector(self):
        self.write_ics(calendar(master(2),exception(8)))
        self.assertEqual(self.call()['status'],'ok')
        self.write_ics(calendar(master(3, '\r\nEXDATE:20261008T040000Z'),exception(8)))
        self.assertEqual(self.call('exdate')['status'],'ok')
        self.assertEqual(json.loads(self.rows()[1]['payload_json'])['school_observation']['data']['status'],'cancelled')
        before=self.counts();latest=self.rows()
        self.write_ics(calendar(master(2)))
        self.assertEqual(self.call('old')['data']['stale'],2)
        self.assertEqual(self.rows(),latest);self.assertEqual(self.counts(),before)
        self.write_ics(calendar(master(3,'\r\nEXDATE:20261008T040000Z').replace('SUMMARY:Lecture','SUMMARY:Conflicting'),exception(8)))
        conflict=self.call('conflict')
        self.assertEqual(conflict['status'],'failed');self.assertIn('student_input_revision_conflict',conflict['gaps'])
        self.assertEqual(self.counts(),before)

    def test_failure_keeps_only_verified_receipts_and_recovers_original(self):
        ingest=self.core_client.ingest;calls=[]
        def interrupted(envelope):
            calls.append(envelope)
            if len(calls)==2: raise CoreUnavailable('injected response loss')
            return ingest(envelope)
        with patch.object(self.core_client,'ingest',side_effect=interrupted):
            result=self.call()
        self.assertEqual(result['status'],'partial',result);self.assert_receipts(result)
        self.assertEqual(len(result['data']['receipts']),1)
        self.assertEqual(self.counts(),(1,1,0,0,0))
        self.write_ics(calendar(master(9)))
        recovered=self.call();self.assertEqual(recovered['status'],'ok',recovered)
        self.assert_receipts(recovered);self.assertEqual(self.counts(),(2,2,0,0,0))
        self.assertEqual([r['version'] for r in self.rows()],[1,1])


class InProcessTests(InputFixture, ConsumerAssertions, unittest.TestCase):
    def cold_restart(self):
        from adapters.secretary_school.service import StudentInputConsumer
        loader=self.consumer.bindings_loader
        self.store.close()
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.core_client=InProcessClient(self.store)
        self.consumer=StudentInputConsumer(self.store,bindings_loader=loader,
            verifier=self.verifier,client=self.core_client)
        self.broker=SchoolBroker(self.store,self.verifier,provider_env={},spool_dir=self.root/'usage',
            student_inputs=self.consumer)

    def test_non_emitting_ancient_series_stop_at_shared_scan_budget(self):
        from adapters.secretary_school import ics_provider as ics
        manifest=self.consumer._event_checkpoints().root/'.migration-manifest'
        before=manifest.read_bytes()
        # Input size does not buy a separate 36,600-step allowance per series.
        for start in ('19000101','20260101'):
            with self.subTest(start=start):
                text=calendar(*(f'UID:u{i:03d}\r\nDTSTART:{start}T040000Z\r\nRRULE:FREQ=YEARLY' for i in range(50)))
                self.write_ics(text)
                budgets=[];step=ics._RecurrenceBudget.step
                def counted(budget):
                    budgets.append(budget);return step(budget)
                with patch.object(ics._RecurrenceBudget,'step',counted), \
                        patch.object(ics,'_rule_dates',wraps=ics._rule_dates) as expand, \
                        patch.object(self.core_client,'ingest',side_effect=AssertionError('scan-budget ingest')) as ingest:
                    result=self.call('scan-'+start)
                self.assertEqual(result['status'],'failed',result)
                self.assertEqual(result['gaps'],['student_input_recurrence_scan_limit'])
                self.assertEqual(len(budgets),ics._STRICT_MAX_SCAN_STEPS+1)
                self.assertEqual(len({id(b) for b in budgets}),1)
                self.assertEqual(budgets[0].used,ics._STRICT_MAX_SCAN_STEPS)
                self.assertLess(expand.call_count,50)
                if start=='19000101':self.assertEqual(expand.call_count,1)
                else:self.assertGreater(expand.call_count,1)
                ingest.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))
                self.assertEqual(manifest.read_bytes(),before)
                for cp in (self.consumer._event_checkpoints(),self.consumer._checkpoints(self.binding)):
                    self.assertEqual(list(cp.root.glob('*.json')),[])

    def test_strict_first_gap_discards_batch_and_stops_next_series(self):
        from adapters.secretary_school import ics_provider as ics
        text=calendar('UID:a\r\nDTSTART:20261007T040000Z',
            'UID:b\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=HOURLY',
            'UID:c\r\nDTSTART:20261007T040000Z')
        with patch.object(ics,'_rule_dates',wraps=ics._rule_dates) as expand:
            result=ics.ICSProvider(text,**self.binding['school'],strict_structure=True).read_timetable()
        self.assertEqual(result.status,'partial');self.assertEqual(result.observations,())
        self.assertEqual(result.gaps,('ics_rrule_unsupported',));self.assertEqual(expand.call_count,2)
        legacy=ics.ICSProvider(text,**self.binding['school']).read_timetable()
        self.assertEqual(legacy.status,'partial');self.assertEqual(len(legacy.observations),2)
        # The legacy per-series scan cap also stops strict intake at its first gap.
        ancient=calendar(*(f'UID:u{i}\r\nDTSTART:19000101T040000Z\r\nRRULE:FREQ=YEARLY' for i in range(3)))
        with patch.object(ics,'_MAX_DAYS',3),patch.object(ics,'_rule_dates',wraps=ics._rule_dates) as expand:
            result=ics.ICSProvider(ancient,**self.binding['school'],strict_structure=True,
                window_start='2026-10-07',window_end='2026-10-12').read_timetable()
        self.assertEqual(result.gaps,('ics_recurrence_scan_bound',))
        self.assertEqual(result.observations,());self.assertEqual(expand.call_count,1)

    def test_strict_quoted_colons_are_parameter_data(self):
        from adapters.secretary_school.ics_provider import validate_ics_structure,_parse
        attendee=calendar('UID:quoted\r\nDTSTART;TZID="UTC":20261007T040000\r\nATTENDEE;CN="Doe: John; Esq":mailto:j@example.com')
        validate_ics_structure(attendee)
        parsed=_parse(attendee,strict_structure=True)[0]
        self.assertEqual(parsed['ATTENDEE'],[({'CN':'Doe: John; Esq'},'mailto:j@example.com')])
        self.write_ics(attendee);result=self.call('quoted-attendee')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        # Unknown timezone resolution is separate from valid content-line syntax.
        quoted=calendar('UID:tz\r\nDTSTART;TZID="Foo:Bar":20261007T040000')
        validate_ics_structure(quoted)
        self.assertEqual(_parse(quoted,strict_structure=True)[0]['DTSTART'],
            [({'TZID':'Foo:Bar'},'20261007T040000')])
        self.assertEqual(_parse(quoted)[0]['DTSTART'],[({'TZID':'Foo'},'Bar":20261007T040000')])

    def test_single_count1001_refuses_before_effect(self):
        from adapters.secretary_school import ics_provider
        self.binding['window_end']='2030-01-01';self.save_bindings()
        self.write_ics(calendar('UID:one\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=1001'))
        manifest=self.consumer._event_checkpoints().root/'.migration-manifest'
        before=manifest.read_bytes()
        with patch.object(ics_provider,'SchoolObservation',wraps=ics_provider.SchoolObservation) as observation, \
                patch.object(self.core_client,'ingest',side_effect=AssertionError('count1001 ingest')) as ingest:
            result=self.call('count1001')
        self.assertEqual(result['status'],'failed',result)
        self.assertEqual(result['gaps'],['student_input_observation_limit'])
        observation.assert_not_called()
        ingest.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))
        self.assertEqual(manifest.read_bytes(),before)
        for cp in (self.consumer._event_checkpoints(),self.consumer._checkpoints(self.binding)):
            self.assertEqual(list(cp.root.glob('*.json')),[])

    def test_maximum_count_batch_is_durable_and_cold_replay_is_idempotent(self):
        from adapters.secretary_school.service import _STUDENT_ICS_MAX_OBSERVATIONS
        maximum=_STUDENT_ICS_MAX_OBSERVATIONS
        self.binding['window_end']='2030-01-01';self.save_bindings()
        self.write_ics(calendar('UID:max\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT='+str(maximum)))
        started=time.monotonic()
        with patch.object(self.consumer,'_save',wraps=self.consumer._save) as save:
            result=self.call('max')
        elapsed=time.monotonic()-started
        print(f'\nB07 maximum batch: {maximum} items in {elapsed:.3f}s; checkpoint saves={save.call_count}',flush=True)
        self.assertLess(elapsed,30)
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(self.counts(),(maximum,maximum,0,0,0))
        self.assertEqual(save.call_count,3)  # registration, batch progress, result
        self.cold_restart()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('maximum cold replay ingest')):
            self.assertEqual(self.call('max'),result)
        self.assertEqual(self.counts(),(maximum,maximum,0,0,0))

    def _history_before_unsubmitted_b(self, *, new_item=False, stop_at_ingest=False, clock_times=None):
        from contextlib import nullcontext
        class Crash(BaseException): pass
        one=lambda seq:master(seq).replace('COUNT=2','COUNT=1')
        self.write_ics(calendar(one(1)));inflight=[]
        def delay_a(envelope):
            inflight.append(copy.deepcopy(envelope));raise Crash()
        with patch.object(self.core_client,'ingest',side_effect=delay_a),self.assertRaises(Crash):
            self.call('history-a')
        self.cold_restart();self.write_ics(calendar(one(2)))
        with patch('assisthub_core.store._now_iso',return_value=clock_times[0]) if clock_times else nullcontext():
            historical=self.call('history-x')['data']['receipts'][0]
        self.store.ingest(inflight[0])  # late A restores seq1 after seq2/X
        self.write_ics(calendar(one(2),*(['UID:new\r\nDTSTART:20261007T080000Z'] if new_item else [])))
        save=self.consumer._save
        def registered(*args,**kwargs):
            save(*args,**kwargs);raise Crash()
        if stop_at_ingest:
            with patch('assisthub_core.store._now_iso',return_value=clock_times[1]) if clock_times else nullcontext(), \
                    patch.object(self.core_client,'ingest',side_effect=Crash),self.assertRaises(Crash):
                self.call('history-b')
        else:
            with patch.object(self.consumer,'_save',side_effect=registered),self.assertRaises(Crash):
                self.call('history-b')
        self.write_ics(calendar(one(3)))
        self.assertEqual(self.call('history-seq3')['status'],'ok')
        self.cold_restart()
        return historical

    def test_unsubmitted_batch_does_not_recover_historical_receipt(self):
        self._history_before_unsubmitted_b();before=self.counts()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('stale ingest')):
            result=self.call('history-b')
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['receipts'],[])
        self.assertEqual(result['data']['stale'],1);self.assertEqual(self.counts(),before)

    def test_unsubmitted_history_and_new_core_failure_exposes_no_old_receipt(self):
        self._history_before_unsubmitted_b(new_item=True);before=self.counts()
        with patch.object(self.core_client,'ingest',side_effect=CoreUnavailable('new item failed')):
            result=self.call('history-b')
        self.assertEqual(result['status'],'unavailable',result)
        self.assertIsNone(result['data']);self.assertEqual(self.counts(),before)

    def _submission_log(self, event_id):
        cp=self.consumer._event_checkpoints()
        for path in cp.root.glob('*.json'):
            record=json.loads(path.read_text())['payload']
            if record['event']['event_id']==event_id:
                return path.with_suffix('.submits.jsonl'),record
        self.fail('missing registered batch')

    def test_receipt_before_submit_start_is_not_recovered(self):
        from datetime import datetime
        old=self._history_before_unsubmitted_b(stop_at_ingest=True)
        path,_=self._submission_log('history-b')
        submitted=json.loads(path.read_text())
        self.assertLess(datetime.fromisoformat(old['recorded_at']),
                        datetime.fromisoformat(submitted['submit_started_at']))
        before=self.counts();result=self.call('history-b')
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['receipts'],[])
        self.assertEqual(result['data']['stale'],1);self.assertEqual(self.counts(),before)

    def _clock_history_recovery(self, historical_time, submit_time, *, new_item=False):
        old=self._history_before_unsubmitted_b(stop_at_ingest=True,new_item=new_item,
            clock_times=(historical_time,submit_time))
        path,_=self._submission_log('history-b');submitted=json.loads(path.read_text())
        self.assertEqual(old['recorded_at'],historical_time)
        self.assertEqual(submitted['submit_started_at'],submit_time)
        old_rowid=self.store.conn.execute('SELECT rowid FROM receipts WHERE receipt_id=?',
            (old['receipt_id'],)).fetchone()[0]
        self.assertLessEqual(old_rowid,submitted['receipt_rowid_hw'])
        before=self.counts()
        with patch.object(self.core_client,'ingest',side_effect=CoreUnavailable('new item failed')) as ingest:
            result=self.call('history-b')
        if new_item:
            self.assertEqual(result['status'],'unavailable',result);self.assertIsNone(result['data'])
            self.assertEqual(result['gaps'],['student_input_core_unavailable']);self.assertEqual(ingest.call_count,1)
        else:
            self.assertEqual(result['status'],'ok',result)
            self.assertEqual(result['data']['receipts'],[]);self.assertEqual(result['data']['stale'],1)
            ingest.assert_not_called()
        self.assertEqual(self.counts(),before)

    def test_equal_time_historical_receipt_is_not_recovered(self):
        self._clock_history_recovery('2026-10-19T00:00:01+00:00','2026-10-19T00:00:01+00:00')

    def test_clock_rollback_historical_receipt_is_not_recovered(self):
        self._clock_history_recovery('2026-10-19T00:00:02+00:00','2026-10-19T00:00:01+00:00')

    def test_clock_rollback_history_and_new_core_failure_exposes_no_old_receipt(self):
        self._clock_history_recovery('2026-10-19T00:00:02+00:00','2026-10-19T00:00:01+00:00',new_item=True)

    def test_clock_rollback_real_commit_is_recovered_after_update(self):
        class Crash(BaseException): pass
        self.write_ics(calendar(master().replace('COUNT=2','COUNT=1')))
        committed=[]
        def commit_then_crash(envelope):
            with patch('assisthub_core.store._now_iso',return_value='2026-10-19T00:00:00+00:00'):
                committed.append(self.store.ingest(envelope))
            raise Crash()
        with patch('assisthub_core.store._now_iso',return_value='2026-10-19T00:00:01+00:00'), \
                patch.object(self.core_client,'ingest',side_effect=commit_then_crash),self.assertRaises(Crash):
            self.call('rollback-commit')
        path,_=self._submission_log('rollback-commit');submitted=json.loads(path.read_text())
        self.assertEqual(submitted['submit_started_at'],'2026-10-19T00:00:01+00:00')
        self.assertEqual(committed[0]['recorded_at'],'2026-10-19T00:00:00+00:00')
        self.write_ics(calendar(master(3).replace('COUNT=2','COUNT=1')))
        self.assertEqual(self.call('rollback-advanced')['status'],'ok')
        self.cold_restart();before=self.counts()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('rollback recovery ingest')) as ingest:
            result=self.call('rollback-commit')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(result['data']['receipts'],committed);self.assertEqual(result['data']['stale'],0)
        ingest.assert_not_called();self.assertEqual(self.counts(),before)

    def test_submit_high_water_above_current_max_fails_closed_for_every_line(self):
        class Crash(BaseException): pass
        with patch.object(self.core_client,'ingest',side_effect=Crash),self.assertRaises(Crash):
            self.call('invalid-hw')
        path,record=self._submission_log('invalid-hw');valid=json.loads(path.read_text())
        self.assertEqual(valid['receipt_rowid_hw'],0)
        later=record['items'][1]['envelope']
        # Include a later item and a later retry of the SAME item: checking
        # only the first/minimum mark would incorrectly permit an ingest.
        for rows in ([dict(valid,receipt_rowid_hw=1)],
                [valid,dict(valid,index=1,idempotency_key=later['idempotency_key'],
                    content_hash=later['content_hash'],receipt_rowid_hw=1)],
                [valid,dict(valid,receipt_rowid_hw=1)]):
            with self.subTest(rows=rows):
                path.write_text(''.join(json.dumps(row)+'\n' for row in rows));self.cold_restart()
                with patch.object(self.core_client,'ingest',side_effect=AssertionError('invalid hw ingest')) as ingest:
                    result=self.call('invalid-hw')
                self.assertEqual(result['status'],'failed',result);self.assertIsNone(result['data'])
                self.assertEqual(result['gaps'],['student_input_recovery_evidence_invalid'])
                ingest.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_receipt_rowid_regression_after_tail_deletion_fails_closed(self):
        class Crash(BaseException): pass
        self.assertEqual(self.call('rowid-seed')['status'],'ok')
        self.write_ics(calendar(master(2)))
        committed=[]
        def commit_then_crash(envelope):
            committed.append(self.store.ingest(envelope))
            raise Crash()
        with patch.object(self.core_client,'ingest',side_effect=commit_then_crash),self.assertRaises(Crash):
            self.call('rowid-regression')
        self.assertEqual(len(committed),1)
        path,_=self._submission_log('rowid-regression');original=path.read_bytes()
        submitted=json.loads(original);hw=submitted['receipt_rowid_hw']
        self.assertGreaterEqual(hw,2)
        with self.store._lock:
            maximum=self.store.conn.execute('SELECT max(rowid) FROM receipts').fetchone()[0]
            self.assertGreater(maximum,hw)
            deleted=self.store.conn.execute('DELETE FROM receipts WHERE rowid>=?',(hw,)).rowcount
            self.store.conn.commit()
            self.assertGreaterEqual(deleted,2)
            maximum=self.store.conn.execute('SELECT coalesce(max(rowid),0) FROM receipts').fetchone()[0]
        self.assertLess(maximum,hw)  # Real DB regression; the durable journal is unchanged.
        self.cold_restart();before=self.counts()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('rowid regression ingest')) as ingest:
            result=self.call('rowid-regression')
        self.assertEqual(result['status'],'failed',result);self.assertIsNone(result['data'])
        self.assertEqual(result['gaps'],['student_input_recovery_evidence_invalid'])
        ingest.assert_not_called();self.assertEqual(self.counts(),before)
        self.assertEqual(path.read_bytes(),original)

    def test_submit_log_fsync_crash_precedes_core_and_retries_unknown(self):
        import stat
        class Crash(BaseException): pass
        fsync=os.fsync;synced=[]
        root=self.consumer._event_checkpoints().root
        def crash_after_directory_sync(fd):
            fsync(fd)
            logs=list(root.glob('*.submits.jsonl'))
            if logs:
                synced.append('directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
                if synced[-1]=='directory':raise Crash()
        with patch('os.fsync',side_effect=crash_after_directory_sync), \
                patch.object(self.core_client,'ingest',side_effect=AssertionError('before fsync')) as ingest, \
                self.assertRaises(Crash):
            self.call('log-fsync')
        ingest.assert_not_called();self.assertEqual(synced,['file','directory'])
        self.assertEqual(self.counts(),(0,0,0,0,0))
        path,_=self._submission_log('log-fsync');self.assertEqual(path.stat().st_mode & 0o777,0o600)
        submitted=json.loads(path.read_text())
        self.assertEqual(submitted['index'],0);self.assertEqual(submitted['receipt_rowid_hw'],0)
        self.cold_restart();result=self.call('log-fsync')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(self.counts(),(2,2,0,0,0))
        self.cold_restart()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('cold replay ingest')):
            self.assertEqual(self.call('log-fsync'),result)
        self.assertEqual(self.counts(),(2,2,0,0,0))

    def test_submit_log_truncated_tail_is_ignored_and_retry_remains_readable(self):
        class Crash(BaseException): pass
        with patch.object(self.core_client,'ingest',side_effect=Crash),self.assertRaises(Crash):
            self.call('torn-log')
        path,record=self._submission_log('torn-log')
        path.write_bytes(b'{"index":0,"idempotency_key":"torn')
        self.cold_restart()
        # Crash after a later item commits, forcing another journal read.
        ingest=self.core_client.ingest
        def commit_then_crash(envelope):
            receipt=ingest(envelope)
            if envelope==record['items'][1]['envelope']:raise Crash()
            return receipt
        with patch.object(self.core_client,'ingest',side_effect=commit_then_crash),self.assertRaises(Crash):
            self.call('torn-log')
        self.assertEqual(self.counts(),(2,2,0,0,0));self.cold_restart()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('torn recovery ingest')):
            result=self.call('torn-log')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(self.counts(),(2,2,0,0,0))

    def test_submit_log_corrupt_middle_fails_closed_before_any_ingest(self):
        class Crash(BaseException): pass
        with patch.object(self.core_client,'ingest',side_effect=Crash),self.assertRaises(Crash):
            self.call('bad-log')
        path,_=self._submission_log('bad-log');valid=path.read_bytes()
        path.write_bytes(valid+b'{broken}\n'+valid)
        self.cold_restart();before=self.counts()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('corrupt ingest')):
            result=self.call('bad-log')
        self.assertEqual(result['status'],'failed',result)
        self.assertEqual(result['gaps'],['student_input_invalid'])
        self.assertIsNone(result['data']);self.assertEqual(self.counts(),before)

    def test_unterminated_submit_line_does_not_prove_commit(self):
        class Crash(BaseException): pass
        ingest=self.core_client.ingest
        def commit_then_crash(envelope):
            ingest(envelope);raise Crash()
        with patch.object(self.core_client,'ingest',side_effect=commit_then_crash),self.assertRaises(Crash):
            self.call('unterminated')
        path,_=self._submission_log('unterminated')
        path.write_bytes(path.read_bytes().removesuffix(b'\n'))
        self.write_ics(calendar(master(9)));self.assertEqual(self.call('advanced')['status'],'ok')
        before=self.counts();self.cold_restart()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('stale ingest')):
            result=self.call('unterminated')
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['receipts'],[])
        self.assertEqual(result['data']['stale'],2);self.assertEqual(self.counts(),before)

    def test_submit_log_entry_must_bind_index_content_and_utc_time(self):
        class Crash(BaseException): pass
        with patch.object(self.core_client,'ingest',side_effect=Crash),self.assertRaises(Crash):
            self.call('invalid-entry')
        path,_=self._submission_log('invalid-entry');valid=json.loads(path.read_text())
        for change in ({'index':99},{'index':True},{'idempotency_key':'foreign'},
                {'content_hash':'sha256:'+'0'*64},{'submit_started_at':'2026-10-19T00:00:00'},
                {'submit_started_at':'2026-10-19T00:00:00+08:00'},
                {'receipt_rowid_hw':-1},{'receipt_rowid_hw':True},{'receipt_rowid_hw':'0'},
                {'receipt_rowid_hw':None}):
            with self.subTest(change=change):
                path.write_text(json.dumps(dict(valid,**change))+'\n')
                self.cold_restart()
                with patch.object(self.core_client,'ingest',side_effect=AssertionError('invalid log ingest')):
                    result=self.call('invalid-entry')
                self.assertEqual(result['status'],'failed',result)
                self.assertEqual(result['gaps'],['student_input_invalid'])
                self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_progress_replace_failure_preserves_intent_and_readback_recovers(self):
        save=self.consumer._save_progress;injected=[]
        def failing(cp,key,record):
            if not injected and any(item['disposition']=='ingested' for item in record['items']):
                injected.append(True)
                original=cp._path(key).read_bytes()
                with patch('os.replace',side_effect=OSError('injected progress replacement failure')):
                    try:save(cp,key,record)
                    finally:
                        self.assertEqual(cp._path(key).read_bytes(),original)
                        self.assertEqual(list(cp.root.glob('.progress-*')),[])
            return save(cp,key,record)
        with patch.object(self.consumer,'_save_progress',side_effect=failing):
            result=self.call('save-failure')
        self.assertEqual(result['status'],'partial',result);self.assert_receipts(result)
        # Failure is now at the batch boundary: both effects have committed,
        # while both checkpoint copies still contain the original pending intent.
        self.assertEqual(injected,[True]);self.assertEqual(self.counts(),(2,2,0,0,0))
        receipts={r['receipt_id'] for r in result['data']['receipts']}
        self.cold_restart()
        result=self.call('save-failure')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual({r['receipt_id'] for r in result['data']['receipts']},receipts)
        self.assertEqual(self.counts(),(2,2,0,0,0))
        for cp in (self.consumer._event_checkpoints(),self.consumer._checkpoints(self.binding)):
            for path in cp.root.glob('*.json'):self.assertEqual(path.stat().st_mode & 0o777,0o600)

    def test_mid_batch_crash_cold_replay_recovers_uncheckpointed_effects(self):
        class Crash(BaseException): pass
        self.write_ics(calendar(master().replace('COUNT=2','COUNT=3')))
        ingest=self.core_client.ingest;committed=[]
        def crash(envelope):
            receipt=ingest(envelope);committed.append(receipt['receipt_id'])
            if len(committed)==2:raise Crash()
            return receipt
        with patch.object(self.core_client,'ingest',side_effect=crash),self.assertRaises(Crash):
            self.call('crash')
        self.assertEqual(self.counts(),(2,2,0,0,0))
        for cp in (self.consumer._event_checkpoints(),self.consumer._checkpoints(self.binding)):
            record=json.loads(next(cp.root.glob('*.json')).read_text())['payload']
            self.assertEqual([item['disposition'] for item in record['items']],['pending']*3)
        self.write_ics(calendar(master(9)))  # cold recovery must use registered input
        self.cold_restart()
        with patch.object(self.core_client,'ingest',wraps=self.core_client.ingest) as retried:
            result=self.call('crash')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(retried.call_count,1);self.assertEqual(self.counts(),(3,3,0,0,0))
        self.assertTrue(set(committed)<={r['receipt_id'] for r in result['data']['receipts']})
        self.assertEqual(self.call('crash'),result)

    def test_crashed_batch_preserves_receipt_after_later_source_update(self):
        class Crash(BaseException): pass
        ingest=self.core_client.ingest;committed=[]
        def crash(envelope):
            receipt=ingest(envelope);committed.append(receipt)
            raise Crash()
        with patch.object(self.core_client,'ingest',side_effect=crash),self.assertRaises(Crash):
            self.call('before-update')
        self.write_ics(calendar(master(9)))
        self.assertEqual(self.call('later-update')['status'],'ok')
        self.assertEqual(self.counts(),(3,3,0,0,0))
        self.cold_restart()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('historical replay ingest')):
            result=self.call('before-update')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(result['data']['receipts'],committed)
        self.assertEqual(result['data']['stale'],1)  # the second item never committed
        self.assertEqual(self.counts(),(3,3,0,0,0))

    def test_duplicate_commit_crash_after_cold_registration_recovers_without_ingest(self):
        self._duplicate_recovery_after_cold_registration(a_before_submit=False)

    def test_duplicate_receipt_after_submit_recovers_despite_old_event_observation(self):
        self._duplicate_recovery_after_cold_registration(a_before_submit=True)

    def _duplicate_recovery_after_cold_registration(self, *, a_before_submit):
        class Crash(BaseException): pass
        self.write_ics(calendar(master().replace('COUNT=2','COUNT=1')))
        inflight=[]
        def delay_a(envelope):
            inflight.append(copy.deepcopy(envelope))
            raise Crash()
        # A has registered and sent an envelope, but Core has not committed it.
        with patch.object(self.core_client,'ingest',side_effect=delay_a),self.assertRaises(Crash):
            self.call('inflight-a')
        self.assertEqual(self.counts(),(0,0,0,0,0))
        self.cold_restart()
        committed=[];accepted=[];append=self.consumer._append_submit
        def commit_a(envelope):
            # B's new pending intent is durable before A completes. A and B
            # use different observed_at values, but the same content identity.
            self.assertNotEqual(envelope['observed_at'],inflight[0]['observed_at'])
            records=[json.loads(p.read_text())['payload']
                for p in self.consumer._event_checkpoints().root.glob('*.json')]
            b=next(r for r in records if r['event']['event_id']=='duplicate-b')
            self.assertEqual(b['write_intent'],['INTENDED'])
            self.assertEqual(b['items'][0]['disposition'],'pending')
            receipt=self.store.ingest(inflight[0]);self.assertEqual(receipt['status'],'accepted')
            accepted.append(receipt)
        def commit_a_before_b_submit(cp,key,index,envelope,complete):
            if a_before_submit:commit_a(envelope)
            return append(cp,key,index,envelope,complete)
        def commit_b(envelope):
            if not a_before_submit:commit_a(envelope)
            receipt=self.store.ingest(envelope)
            self.assertEqual(receipt['status'],'duplicate');committed.append(receipt)
            raise Crash()  # B has committed, but saved no progress.
        with patch.object(self.consumer,'_append_submit',side_effect=commit_a_before_b_submit), \
                patch.object(self.core_client,'ingest',side_effect=commit_b),self.assertRaises(Crash):
            self.call('duplicate-b')
        self.assertEqual(self.counts(),(1,2,0,0,0))
        self.write_ics(calendar(master(9).replace('COUNT=2','COUNT=1')))
        self.assertEqual(self.call('new-version')['status'],'ok')
        before=self.counts();self.cold_restart()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('duplicate recovery ingest')) as ingest:
            result=self.call('duplicate-b')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        # Original A/B ordering has two qualifying receipts: the prescribed
        # lowest rowid returns A. The companion commits A before B samples its
        # high-water mark, so only B's duplicate can qualify.
        self.assertEqual(result['data']['receipts'],committed if a_before_submit else accepted)
        self.assertEqual(result['data']['stale'],0)
        ingest.assert_not_called();self.assertEqual(self.counts(),before)

    def test_recovery_selects_earliest_qualifying_receipt(self):
        class Crash(BaseException): pass
        self.write_ics(calendar(master().replace('COUNT=2','COUNT=1')))
        committed=[]
        def commit_twice(envelope):
            with patch('assisthub_core.store._now_iso',return_value='2026-10-19T00:00:02+00:00'):
                committed.append(self.store.ingest(envelope))
            with patch('assisthub_core.store._now_iso',return_value='2026-10-19T00:00:00+00:00'):
                self.assertEqual(self.store.ingest(envelope)['status'],'duplicate')
            raise Crash()
        with patch.object(self.core_client,'ingest',side_effect=commit_twice),self.assertRaises(Crash):
            self.call('earliest')
        self.write_ics(calendar(master(9).replace('COUNT=2','COUNT=1')))
        self.assertEqual(self.call('advanced')['status'],'ok')
        before=self.counts();self.cold_restart()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('earliest recovery ingest')):
            result=self.call('earliest')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(result['data']['receipts'],committed);self.assertEqual(self.counts(),before)

    def test_receipt_at_submit_start_is_recovered(self):
        class Crash(BaseException): pass
        self.write_ics(calendar(master().replace('COUNT=2','COUNT=1')))
        committed=[]
        def commit_then_crash(envelope):
            committed.append(self.store.ingest(envelope));raise Crash()
        with patch('assisthub_core.store._now_iso',return_value='2026-10-19T00:00:00+00:00'), \
                patch.object(self.core_client,'ingest',side_effect=commit_then_crash),self.assertRaises(Crash):
            self.call('equal-time')
        self.write_ics(calendar(master(9).replace('COUNT=2','COUNT=1')))
        self.assertEqual(self.call('advanced')['status'],'ok')
        self.cold_restart();before=self.counts()
        with patch.object(self.core_client,'ingest',side_effect=AssertionError('equal-time recovery ingest')):
            result=self.call('equal-time')
        self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        self.assertEqual(result['data']['receipts'],committed);self.assertEqual(self.counts(),before)

    def test_global_expansion_count_budget_stops_before_observation_allocation(self):
        from adapters.secretary_school import ics_provider,service
        # Two small series, each individually legal; no short date window hiding
        # the amplification. Count real constructors, not a post-read list length.
        text=calendar(*(f'UID:u{i}\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=1000' for i in range(2)))
        self.binding['window_end']='2030-01-01';self.save_bindings();self.write_ics(text)
        manifest=self.consumer._event_checkpoints().root/'.migration-manifest'
        before=manifest.read_bytes()
        built=[];actual=ics_provider.SchoolObservation
        def observation(*args,**kwargs):
            result=actual(*args,**kwargs);built.append(result);return result
        with patch.object(ics_provider,'SchoolObservation',side_effect=observation), \
                patch.object(self.core_client,'ingest',side_effect=AssertionError('over-budget ingest')) as ingest:
            result=self.call('global-count')
        self.assertEqual(result['status'],'failed',result)
        self.assertEqual(result['gaps'],['student_input_observation_limit'])
        self.assertEqual(len(built),service._STUDENT_ICS_MAX_OBSERVATIONS)
        ingest.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))
        self.assertEqual(manifest.read_bytes(),before)
        for cp in (self.consumer._event_checkpoints(),self.consumer._checkpoints(self.binding)):
            self.assertEqual(list(cp.root.glob('*.json')),[])

    def test_expansion_envelope_byte_budget_includes_master_revision(self):
        from adapters.secretary_school import ics_provider,service
        from assisthub_core.contracts import canonical_json
        text=calendar('UID:long\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=1000\r\nSUMMARY:'+'x'*9000)
        self.assertLess(len(text.encode()),10_000)
        self.binding['window_end']='2030-01-01';self.save_bindings();self.write_ics(text)
        manifest=self.consumer._event_checkpoints().root/'.migration-manifest'
        before=manifest.read_bytes()
        actual=ics_provider.SchoolObservation;built=[];sizes=[]
        def observation(*args,**kwargs):
            result=actual(*args,**kwargs);built.append(result);return result
        make_envelope=__import__('assisthub_core.contracts',fromlist=['make_envelope']).make_envelope
        def envelope(*args,**kwargs):
            result=make_envelope(*args,**kwargs)
            self.assertIn('ics_master_revision',result['payload']['school_observation']['data'])
            sizes.append(len(canonical_json(result).encode('utf-8')));return result
        with patch.object(ics_provider,'SchoolObservation',side_effect=observation), \
                patch('assisthub_core.contracts.make_envelope',side_effect=envelope), \
                patch.object(self.core_client,'ingest',side_effect=AssertionError('over-budget ingest')) as ingest:
            result=self.call('global-bytes')
        self.assertEqual(result['status'],'failed',result)
        self.assertEqual(result['gaps'],['student_input_envelope_bytes_limit'])
        self.assertGreater(len(built),0);self.assertLess(len(built),1000)
        # Exactly one candidate is estimated then refused BEFORE construction.
        self.assertEqual(len(sizes),len(built)+1)
        self.assertLessEqual(sum(sizes[:-1]),service._STUDENT_ICS_MAX_ENVELOPE_BYTES)
        self.assertGreater(sum(sizes),service._STUDENT_ICS_MAX_ENVELOPE_BYTES)
        ingest.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))
        self.assertEqual(manifest.read_bytes(),before)
        for cp in (self.consumer._event_checkpoints(),self.consumer._checkpoints(self.binding)):
            self.assertEqual(list(cp.root.glob('*.json')),[])

    def test_malformed_calendar_structure_never_empty_or_ok(self):
        samples=(
            'BEGIN:VCALENDAR\r\nNOT AN ICS PROPERTY\r\nEND:VCALENDAR\r\n',
            'BEGIN:VCALENDAR\r\nBEGIN:VTODO\r\nEND:VCALENDAR\r\n',
            calendar(master()+'\r\nBEGIN:VALARM\r\nEND:VTODO'))
        for index,text in enumerate(samples):
            with self.subTest(index=index):
                self.write_ics(text)
                with patch.object(self.core_client,'ingest',side_effect=AssertionError('malformed ingest')) as ingest:
                    result=self.call('malformed-'+str(index))
                self.assertEqual(result['status'],'failed',result)
                self.assertTrue(result['gaps']);ingest.assert_not_called()
                self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_strict_parser_is_opt_in_for_other_callers(self):
        from adapters.secretary_school.ics_provider import ICSProvider
        text='BEGIN:VCALENDAR\r\nNOT AN ICS PROPERTY\r\nEND:VCALENDAR\r\n'
        self.assertEqual(ICSProvider(text,**self.binding['school']).read_timetable().status,'empty')
        strict=ICSProvider(text,**self.binding['school'],strict_structure=True).read_timetable()
        self.assertEqual(strict.status,'partial');self.assertEqual(strict.observations,())
        self.assertTrue(strict.gaps)

    def test_command_and_response_contract(self):
        from adapters.secretary_school.school_commands import parse_command,STUDENT_NATIVE_COMMANDS
        from adapters.secretary_school.broker import _validate_student_response
        self.assertIn('import_student_ics',STUDENT_NATIVE_COMMANDS)
        self.assertEqual(parse_command('student input ics school'),('import_student_ics',{'input_selector':'school'}))
        for text in ('student input ics ../private','student input ics school extra','student input ics '):
            self.assertIsNone(parse_command(text))
        result=self.call();_validate_student_response('import_student_ics',{'input_selector':'school'},result)
        for mutate in (lambda r:r['data'].__setitem__('unchanged',True),
                lambda r:r['data']['receipts'][0].__setitem__('idempotency_key','manual:foreign'),
                lambda r:r.__setitem__('status','empty')):
            bad=copy.deepcopy(result);mutate(bad)
            with self.assertRaises(ValueError):_validate_student_response('import_student_ics',{'input_selector':'school'},bad)

    def test_batch_parser_and_ambiguous_cancel_refuse_before_effect(self):
        for text in (calendar(master(),'UID:bad\r\nDTSTART:20261007T120000Z\r\nDTEND:20261007T110000Z'),
                calendar(*(f'UID:u{i}\r\nDTSTART:20261007T040000Z' for i in range(1001)))):
            self.write_ics(text);self.assertEqual(self.call('invalid-'+str(len(text)))['status'],'failed')
            self.assertEqual(self.counts(),(0,0,0,0,0))
        self.write_ics(calendar(master()));self.assertEqual(self.call()['status'],'ok')
        before=self.counts();self.write_ics(calendar('UID:lecture\r\nSEQUENCE:2\r\nSTATUS:CANCELLED'))
        self.assertEqual(self.call('ambiguous')['status'],'failed');self.assertEqual(self.counts(),before)

    def test_explicit_host_timezone_resolves_legal_floating_time(self):
        self.write_ics(calendar('UID:floating\r\nDTSTART:20261007T120000\r\nDTEND:20261007T130000'))
        result=self.call();self.assertEqual(result['status'],'ok',result);self.assert_receipts(result)
        data=json.loads(self.rows()[0]['payload_json'])['school_observation']['data']
        self.assertEqual(data['start_at'],'2026-10-07T12:00:00+00:00')

    def test_invalid_binding_precedes_runtime_secrets_and_core_allocation(self):
        from adapters.secretary_school import core_runtime
        self.mapping.write_text('{invalid-json')
        with patch.object(core_runtime,'load_key',side_effect=AssertionError('credential read forbidden')) as key, \
                patch('assisthub_core.server.CoreServer',side_effect=AssertionError('Core allocation forbidden')) as core:
            with self.assertRaises(ValueError):core_runtime.build_runtime(self.config,provider_env={})
        key.assert_not_called();core.assert_not_called()

    def test_binding_schema_identity_and_safe_path_checks(self):
        from adapters.secretary_school.core_runtime import load_student_input_bindings
        for change in (lambda b:b.__setitem__('principal',dict(self.binding['principal'],sender='foreign')),
                lambda b:b['school'].__setitem__('term_ref',None),
                lambda b:b.__setitem__('window_end',b['window_start']),
                lambda b:b.__setitem__('file','relative.ics')):
            self.bindings={'school':copy.deepcopy(self.binding)};change(self.bindings['school']);self.save_bindings()
            with self.assertRaises(ValueError):load_student_input_bindings(self.config)
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_turncap_expiry_payload_and_original_intent_binding(self):
        event=self.event();args={'input_selector':'school'}
        wrong_text=dict(event,text='student input ics another')
        cap=self.signer.issue(wrong_text,'import_student_ics',args)
        self.assertEqual(self.call(credential=cap)['status'],'failed')
        cap=self.signer.issue(event,'import_student_ics',{'input_selector':'another'})
        self.assertEqual(self.call(credential=cap)['status'],'failed')
        cap=TurnSigner(b'i'*32,owner='owner',chat='chat',clock=lambda:1).issue(event,'import_student_ics',args)
        self.assertEqual(self.call(credential=cap)['status'],'failed')
        cap=self.signer.issue(event,'import_student_ics',args);cap['claims']['event']['sender']='foreign'
        self.assertEqual(self.call(credential=cap)['status'],'failed');self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_unconfigured_input_is_unavailable_and_existing_native_commands_survive(self):
        self.broker.student_inputs=None
        self.assertEqual(self.call(),{'status':'unavailable','data':None,'gaps':['student_inputs_unconfigured']})
        from adapters.secretary_school.school_commands import parse_command,STUDENT_COMMANDS
        self.assertEqual(parse_command('student deadline school task'),
            ('submit_student_deadline',{'school_selector':'school','task_id':'task'}))
        self.assertNotIn('import_student_ics',STUDENT_COMMANDS)
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_binding_revoke_symlink_permissions_and_nonce(self):
        event=self.event();args={'input_selector':'school'};cap=self.signer.issue(event,'import_student_ics',args)
        self.assertEqual(self.call(credential=cap)['status'],'ok');before=self.counts()
        self.assertEqual(self.call(credential=cap)['status'],'failed')
        self.assertEqual(self.call('wrong-selector','missing')['status'],'failed')
        self.bindings={};self.save_bindings()
        self.assertEqual(self.call()['status'],'failed');self.assertEqual(self.counts(),before)
        self.bindings={'school':self.binding};self.save_bindings()
        self.file.chmod(0o644);self.assertEqual(self.call('unsafe')['status'],'failed')
        self.file.chmod(0o600);target=self.file.with_suffix('.original');self.file.rename(target);self.file.symlink_to(target)
        self.assertEqual(self.call('link')['status'],'failed');self.assertEqual(self.counts(),before)

    def test_commit_then_lost_response_readback_avoids_new_receipt(self):
        ingest=self.core_client.ingest
        def lost(envelope):
            ingest(envelope);raise CoreUnavailable('injected after commit')
        with patch.object(self.core_client,'ingest',side_effect=lost):result=self.call()
        self.assertEqual(result['status'],'unavailable');self.assertIsNone(result['data'])
        self.assertEqual(self.counts(),(1,1,0,0,0))
        self.assertEqual(self.call()['status'],'ok');self.assertEqual(self.counts(),(2,2,0,0,0))

    def test_fabricated_receipt_is_never_exposed(self):
        def fabricated(envelope):
            return dict(receipt_id='invented',idempotency_key=envelope['idempotency_key'],status='accepted',
                content_hash=envelope['content_hash'],recorded_at='2026-10-18T00:00:00Z',detail=None)
        with patch.object(self.core_client,'ingest',side_effect=fabricated):result=self.call()
        self.assertEqual(result['status'],'failed');self.assertIsNone(result['data'])
        self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_fixed_namespace_cold_replay_and_manifest_fail_closed(self):
        from adapters.secretary_school.service import StudentInputConsumer
        first=self.call();before=self.counts()
        self.write_ics(calendar(master(9)))
        self.broker.student_inputs=StudentInputConsumer(self.store,bindings_loader=self.consumer.bindings_loader,
            verifier=self.verifier,client=self.core_client)
        self.assertEqual(self.call(),first);self.assertEqual(self.counts(),before)
        durable=self.consumer._event_checkpoints();manifest=durable.root/'.migration-manifest'
        saved=manifest.read_bytes();manifest.unlink()
        result=self.call();self.assertEqual(result['status'],'failed')
        self.assertIn('student_input_migration_incomplete',result['gaps']);self.assertEqual(self.counts(),before)
        manifest.write_bytes(saved);manifest.chmod(0o600)
        self.binding['checkpoint_dir']=str(self.root/'moved-cp');self.save_bindings()
        self.assertEqual(self.call()['status'],'failed');self.assertEqual(self.counts(),before)

    def test_manifest_registration_precedes_effect_and_restores_missing_fixed_record(self):
        from adapters.google_sources.mail_processing import stage_key,digest
        ingest=self.core_client.ingest
        def inspect(envelope):
            durable=self.consumer._event_checkpoints();manifest=self.consumer._migration_manifest(durable)
            self.assertEqual(manifest['phase'],'ACTIVE');self.assertEqual(len(manifest['required']),1)
            self.assertEqual(set(manifest['snapshots']),set(manifest['required']))
            return ingest(envelope)
        with patch.object(self.core_client,'ingest',side_effect=inspect):first=self.call()
        event=self.event();key=stage_key(digest(dict(principal=[event[k] for k in ('sender','chat','profile')],
            event_id=event['event_id'],operation='import_student_ics')),'verified',rule_version='student-ics-1')
        durable=self.consumer._event_checkpoints();durable._path(key).unlink()
        before=self.counts();self.assertEqual(self.call(),first);self.assertEqual(self.counts(),before)
        manifest=json.loads((durable.root/'.migration-manifest').read_text());manifest['required']={}
        (durable.root/'.migration-manifest').write_text(json.dumps(manifest))
        self.assertEqual(self.call()['status'],'failed');self.assertEqual(self.counts(),before)

    def test_prepared_activation_resumes_and_unregistered_record_refuses(self):
        # Simulate a crash after durable PREPARED but before activation/copy.
        durable=self.consumer._event_checkpoints();manifest=self.consumer._migration_manifest(durable)
        self.assertEqual(manifest['phase'],'PREPARED')
        first=self.call();self.assertEqual(first['status'],'ok')
        self.assertEqual(self.consumer._migration_manifest(durable)['phase'],'ACTIVE')
        checkpoint=next(durable.root.glob('*.json'))
        record=json.loads(checkpoint.read_text())['payload']
        record['event']['event_id']='unregistered';record['seal']=self.consumer._seal(record)
        from adapters.google_sources.mail_processing import stage_key,digest
        event=record['event'];key=stage_key(digest(dict(principal=[event[k] for k in ('sender','chat','profile')],
            event_id=event['event_id'],operation='import_student_ics')),'verified',rule_version='student-ics-1')
        durable.save_stage(key,'verified',record);before=self.counts()
        self.assertEqual(self.call('other')['status'],'failed');self.assertEqual(self.counts(),before)

    def test_missing_required_identity_cannot_be_rebuilt_from_subset(self):
        self.call();durable=self.consumer._event_checkpoints();manifest=self.consumer._migration_manifest(durable)
        key=next(iter(manifest['required']))
        durable._path(key).unlink();Path(self.binding['checkpoint_dir'],key+'.json').unlink()
        manifest['snapshots']={};self.consumer._save_migration_manifest(durable,manifest)
        before=self.counts();self.assertEqual(self.call('new')['status'],'failed');self.assertEqual(self.counts(),before)


class HostSocketTests(InputFixture, ConsumerAssertions, unittest.TestCase):
    """Host execution required; never skip or substitute a fake for bind EPERM."""
    def setup_core(self):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        self.core=CoreServer(self.root/'core.db',self.root/'blobs',self.root/'c.sock',
            host_socket_path=self.root/'h.sock',p34_key=b'p'*32)
        self.addCleanup(self.core.stop);self.core.start()
        self.store=self.core.store;self.core_client=CoreClient(self.root/'h.sock')

    def setup_broker(self):
        from adapters.secretary_school.broker import BrokerServer,BrokerClient
        self.server=BrokerServer(self.root/'b.sock',self.broker,school_uid=os.geteuid())
        self.addCleanup(self.server.stop);self.server.start()
        self.socket_client=BrokerClient(self.root/'b.sock',timeout=5)

    def call(self,event_id='first',selector='school',credential=None):
        event=self.event(event_id,selector);args={'input_selector':selector}
        return self.socket_client.call_sync('import_student_ics',args,
            credential or self.signer.issue(event,'import_student_ics',args))


class HostRuntimeTests(unittest.TestCase):
    """Actual build_runtime mounts the optional consumer; synthetic identity only."""
    def test_runtime_mounted_and_unconfigured_consumer(self):
        from types import SimpleNamespace
        from adapters.secretary_school import core_runtime,broker
        from adapters.secretary_school.turn_auth import TurnSigner
        for configured in (True,False):
            with self.subTest(configured=configured), tempfile.TemporaryDirectory(prefix='b07r-') as temp, \
                    patch.dict(os.environ,{},clear=True):
                root=Path(temp).resolve();root.chmod(0o700)
                home=root/'home';home.mkdir(mode=0o700);os.environ['HOME']=str(home)
                key=root/'synthetic-turn.key';key.write_bytes(b'i'*32);key.chmod(0o600)
                source=root/'input.ics';source.write_text(calendar(master()));source.chmod(0o600)
                mapping=root/'inputs.json'
                binding=dict(kind='ics',principal=dict(sender='owner',chat='chat',profile='secretary-school'),
                    school=dict(site_ref='site',account_ref='account',term_ref='T2',course_ref=41,cohort_ref='B'),
                    file=str(source),window_start='2026-10-07',window_end='2026-10-12',timezone_ref='UTC',checkpoint_dir=str(root/'cp'))
                mapping.write_text(json.dumps(dict(version=1,bindings={'school':binding})));mapping.chmod(0o600)
                (root/'release').mkdir(mode=0o700)
                config=dict(source_root=str(Path(core_runtime.__file__).resolve().parents[2]),owner='owner',chat='chat',
                    school_user='synthetic-school',core_turn_key_file=str(key),usage_spool=str(root/'usage'),
                    broker_socket=str(root/'b.sock'),core=dict(db=str(root/'db'),blobs=str(root/'blobs'),
                    socket=str(root/'c.sock'),host_socket=str(root/'h.sock')),
                    release=dict(root=str(root/'release'),targets={},hermes_python='unused',hermes_source='unused',
                    tools=[],scenario_command=system_probe_command('true')))
                if configured:config['student_inputs_file']=str(mapping)
                # Only the distinct account lookup/peer UID are declared metadata
                # fixtures; constructor, runtime, auth, IPC and receipts are real.
                uid=os.geteuid()+10000
                with patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=uid)):
                    core,server=core_runtime.build_runtime(config,provider_env={})
                core.start();server.start()
                try:
                    consumer=server.server.broker.student_inputs
                    if configured:
                        self.assertIsNotNone(consumer)
                        consumer.bootstrap_migration(dict(assurance='PROVEN',basis=dict(kind='trusted_install_empty',
                            reference='new-runtime-fixture',cutoff='2026-10-18'),required={},sources=[]))
                    else:self.assertIsNone(consumer)
                    event=dict(sender='owner',chat='chat',profile='secretary-school',event_id='runtime',text='student input ics school')
                    args={'input_selector':'school'};cap=TurnSigner(b'i'*32,owner='owner',chat='chat').issue(event,'import_student_ics',args)
                    with patch.object(broker,'peer_uid',return_value=uid):
                        result=broker.BrokerClient(root/'b.sock',timeout=5).call_sync('import_student_ics',args,cap)
                    self.assertEqual(result['status'],'ok' if configured else 'unavailable',result)
                    self.assertEqual(core.store.conn.execute('SELECT count(*) FROM source_events').fetchone()[0],2 if configured else 0)
                finally:
                    server.stop();core.stop()


if __name__=='__main__':unittest.main()
