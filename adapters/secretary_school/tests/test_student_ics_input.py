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
import unittest
from unittest.mock import patch

from assisthub_core.store import Store
from assisthub_core.core_protocol import CoreUnavailable
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.secretary_school.runtime import SchoolBroker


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
        self.store=Store(self.root/'core.db',self.root/'blobs');self.addCleanup(self.store.close)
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
    def test_global_expansion_count_budget_stops_before_observation_allocation(self):
        from adapters.secretary_school import ics_provider,service
        # Two small series, each individually legal; no short date window hiding
        # the amplification. Count real constructors, not a post-read list length.
        text=calendar(*(f'UID:u{i}\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=1000' for i in range(2)))
        self.binding['window_end']='2030-01-01';self.save_bindings();self.write_ics(text)
        built=[];actual=ics_provider.SchoolObservation
        def observation(*args,**kwargs):
            result=actual(*args,**kwargs);built.append(result);return result
        with patch.object(ics_provider,'SchoolObservation',side_effect=observation), \
                patch.object(self.core_client,'ingest',side_effect=AssertionError('over-budget ingest')) as ingest:
            result=self.call('global-count')
        self.assertEqual(result['status'],'failed',result)
        self.assertEqual(len(built),service._STUDENT_ICS_MAX_OBSERVATIONS)
        ingest.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_expansion_envelope_byte_budget_includes_master_revision(self):
        from adapters.secretary_school import ics_provider,service
        from assisthub_core.contracts import canonical_json
        text=calendar('UID:long\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=1000\r\nSUMMARY:'+'x'*9000)
        self.assertLess(len(text.encode()),10_000)
        self.binding['window_end']='2030-01-01';self.save_bindings();self.write_ics(text)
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
        self.assertGreater(len(built),0);self.assertLess(len(built),1000)
        # Exactly one candidate is estimated then refused BEFORE construction.
        self.assertEqual(len(sizes),len(built)+1)
        self.assertLessEqual(sum(sizes[:-1]),service._STUDENT_ICS_MAX_ENVELOPE_BYTES)
        self.assertGreater(sum(sizes),service._STUDENT_ICS_MAX_ENVELOPE_BYTES)
        ingest.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))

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
                    tools=[],scenario_command=['/usr/bin/true']))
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
