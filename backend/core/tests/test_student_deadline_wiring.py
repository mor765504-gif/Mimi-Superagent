from core.tests.authority_fixture import client_for
"""D18 Core-owned Student wiring; synthetic sources and real AF_UNIX."""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote
from unittest.mock import patch
from types import SimpleNamespace

from assisthub_core import contracts as c, interpretation, tasks
from assisthub_core.server import CoreServer
from assisthub_core.store import Store
from assisthub_core.core_protocol import CoreClient, CoreError
from core.tests.test_mail_interpretation_wiring import NOW


class StudentDeadlineWiringTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='d18-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db, self.blobs = self.root/'db', self.root/'blobs'
        with Store(self.db, self.blobs) as store:
            self.task = store.command('record_task', {'title':'Essay', 'due':'2026-10-10'}, NOW)['task']
        # This fixture deliberately seeds an original DB before host startup.
        adoption = patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1')
        adoption.start(); self.addCleanup(adoption.stop)
        self.school = dict(site_ref='fixture-site', account_ref='fixture-student', term_ref='T2',
                           course_ref=42, kind='course_module', object_id=81, cohort_ref='B')
        self.identity = {k:self.school[k] for k in ('site_ref','account_ref')}
        self.pack = dict(checkpoint_dir=str(self.root/'checkpoints'), admin_grants={}, school_grants={'school':dict(
            owner_ref='legacy', scope='shared', operations=['submit_student_deadline'], **self.identity)},
            deadline_bindings=[dict(school_selector='school',school_ref=self.school,task_id=self.task['task_id'],
                                    deadline_authority='lms',authority_task_version=1)])
        self.server = None
        self.addCleanup(self.close)
    def close(self):
        if self.server:
            self.server.stop()
            self.server = None
    def gateway_factory(self, identity=None):
        # Actual adapter gateway construction; node is never invoked by deadline apply.
        from adapters.moodle_gateway.runtime import runtime_factory
        config = dict(owner_ref='legacy',chat_ref='fixture-chat', **(identity or self.identity),
                      delivery_binding=None,spool_dir=str(self.root/'spool'),
                      core_socket=str(self.root/'c.sock'),core_host_socket=str(self.root/'h.sock'),limits={'max_file_bytes':1024})
        return runtime_factory(config,environ={'ASSISTHUB_MATERIAL_STAGING_DIR':str(self.root/'staging'),
            'MOODLE_GATEWAY_AUTH_STATE_REF':str(self.root/'never-read-auth.json')})
    def start(self, *, pack=None, gateway=True, identity=None):
        self.server = CoreServer(self.db,self.blobs,self.root/'c.sock',host_socket_path=self.root/'h.sock',
            service_scopes={},student_pack=pack or self.pack,
            moodle_gateway_factory=self.gateway_factory(identity) if gateway else None)
        self.server.start()
        self.public,self.host = client_for(self.server),CoreClient(self.root/'h.sock')
    def source(self, *, school=None, data=None):
        ref = dict(school or self.school,cohort_ref=(school or {}).get('cohort_ref',None))
        payload = {'school_observation':dict(ref=ref,category='assignment',source_ref=dict(
            site_ref=ref['site_ref'],account_ref=ref['account_ref'],course_id=ref['course_ref'],kind=ref['kind'],object_id=ref['object_id']),
            revision='1',data=data or dict(due_at='2026-10-15',deadline_role='lms',deadline_audience='global'),
            material_refs=[],evidence_items=[]),'coverage_gaps':[]}
        env = c.make_envelope('moodle','school/v1/'+quote(c.canonical_json(ref),safe=''),'school_observation',payload,NOW.isoformat())
        receipt=self.public.ingest(env)
        row=self.server.store.conn.execute(
            'SELECT e.* FROM receipts r JOIN source_events e ON e.id=r.event_id WHERE r.receipt_id=?',
            (receipt['receipt_id'],)).fetchone()
        return {k:row[k] for k in ('source','idempotency_key','version','content_hash')}
    def proposal(self, ref, *, version=1, due='2026-10-15'):
        p = dict(request_key='',proposal_hash='0'*64,observation_refs=[ref],expected_versions=[dict(
            object_kind='task',object_id=self.task['task_id'],version=version)],effects=[dict(type='reschedule_task',args=dict(
            task_id=self.task['task_id'],due=due,expected_version=version))])
        p['request_key'] = interpretation.student_deadline_request_key(p,owner_ref='legacy',scope='shared')
        p['proposal_hash'] = c.interpretation_proposal_hash(p)
        return p
    def submit(self, proposal, selector='school', client=None):
        return (client or self.host).service('state_interpretation','submit_student_deadline',proposal,scope=selector)
    def test_constructor_gateway_and_real_socket_one_effect(self):
        self.start()
        self.assertEqual({k:self.server.moodle_gateway.host[k] for k in self.identity},self.identity)
        p=self.proposal(self.source())
        with self.assertRaises(CoreError) as denied:self.submit(p,client=self.public)
        self.assertEqual(denied.exception.code,'SERVICE_REJECTED')
        applied=self.submit(p)
        self.assertTrue(applied['applied'])
        self.assertEqual(tasks._row(self.server.store.conn,self.task['task_id'])['due_at'],'2026-10-15')
        self.assertEqual(self.submit(p),applied)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0],1)
    def test_store_accepts_only_trusted_deadline_kwargs(self):
        with Store(self.db,self.blobs) as store:
            with self.assertRaises(c.ContractError):
                store.command('apply_student_deadline',{},NOW,school_selector='school',student_pack=self.pack,moodle_identity=self.identity)
    def test_gateway_missing_mismatched_and_missing_host_identity_refuse(self):
        for which in ('none','site','account','missing-host'):
            with self.subTest(which=which):
                self.close()
                if which=='missing-host':
                    self.server=CoreServer(self.db,self.blobs,self.root/'c.sock',host_socket_path=self.root/'h.sock',
                        service_scopes={},student_pack=self.pack,moodle_gateway_factory=lambda *a,**kw:SimpleNamespace(host={}))
                    self.server.start()
                    self.public,self.host=client_for(self.server),CoreClient(self.root/'h.sock')
                else:
                    identity=dict(self.identity)
                    if which in ('site','account'):identity[which+'_ref']='wrong'
                    self.start(gateway=which!='none',identity=identity)
                result=self.submit(self.proposal(self.source()))
                self.assertEqual(result['reason'],'school_source_authority_unavailable')
                self.assertEqual(tasks._row(self.server.store.conn,self.task['task_id'])['version'],1)
    def test_invalid_pack_and_missing_host_refuse_before_store_allocation(self):
        for which in ('field','relative-path','duplicate','version','operation','host'):
            pack=copy.deepcopy(self.pack)
            if which=='field':pack['trusted']=True
            if which=='relative-path':pack['checkpoint_dir']='relative'
            if which=='duplicate':pack['deadline_bindings']*=2
            if which=='version':pack['deadline_bindings'][0]['authority_task_version']=True
            if which=='operation':pack['school_grants']['school']['operations']=['execute']
            with self.subTest(which=which),patch('assisthub_core.store.Store') as allocate:
                with self.assertRaises((c.ContractError,ValueError)):
                    CoreServer(self.root/'never/db',self.blobs,self.root/'c.sock',student_pack=pack,
                        host_socket_path=None if which=='host' else self.root/'h.sock')
                allocate.assert_not_called()
    def test_unconfigured_selector_revocation_and_replay_after_restart(self):
        self.start()
        p=self.proposal(self.source());first=self.submit(p)
        self.assertTrue(first['applied'])
        self.close();self.start()
        self.assertEqual(self.submit(p),first)
        with self.assertRaises(CoreError):self.submit(p,'absent')
        self.server.services.student_deadline.student_pack['school_grants']['school']['operations']=[]
        self.assertEqual(self.submit(p)['reason'],'student_deadline_unconfigured')
        self.assertEqual(tasks._row(self.server.store.conn,self.task['task_id'])['version'],2)
    def test_manual_edit_invalidates_authority_pin_even_with_new_cas(self):
        self.start()
        ref=self.source()
        self.public.tool('reschedule_task',dict(task_id=self.task['task_id'],due='2026-10-11'))
        self.assertEqual(self.submit(self.proposal(ref,version=2))['reason'],'deadline_authority_unresolved')
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0],0)
    def test_native_map_cohort_scope_source_and_protected_authority(self):
        self.start()
        for field,value,reason in [('site_ref','other','school_target_identity_mismatch'),('account_ref','other','school_target_identity_mismatch'),
                ('course_ref','42','school_target_identity_mismatch'),('object_id','81','school_target_identity_mismatch'),
                ('term_ref','T3','school_target_identity_mismatch'),('kind','assignment','school_target_identity_mismatch'),
                ('cohort_ref','A','school_cohort_unresolved')]:
            school={**self.school,field:value}
            with self.subTest(field=field):
                ref=self.source(school=school,data=dict(due_at='2026-10-15',deadline_role='extension',deadline_audience='cohort'))
                self.assertEqual(self.submit(self.proposal(ref))['reason'],reason)
        ref=self.source()
        svc=self.server.services.student_deadline
        for owner,scope in [('other','shared'),('legacy','private')]:
            svc.student_pack['school_grants']['school'].update(owner_ref=owner,scope=scope)
            self.assertEqual(self.submit(self.proposal(ref))['reason'],'authority_unavailable')
        svc.student_pack['school_grants']['school'].update(owner_ref='legacy',scope='shared')
        svc.student_pack['deadline_bindings'][0]['deadline_authority']='manual'
        self.assertEqual(self.submit(self.proposal(ref))['reason'],'protected_deadline_authority')
    def test_single_effect_exact_vector_and_trusted_kwargs_cannot_cross_commands(self):
        self.start()
        p=self.proposal(self.source())
        bad=copy.deepcopy(p);bad['effects'].append(copy.deepcopy(bad['effects'][0]))
        bad['proposal_hash']=c.interpretation_proposal_hash(bad)
        with self.assertRaises(CoreError) as denied:self.submit(bad)
        self.assertEqual(denied.exception.code,'BAD_REQUEST')
        bad=copy.deepcopy(p);bad['expected_versions'][0]['version']=2
        bad['proposal_hash']=c.interpretation_proposal_hash(bad)
        with self.assertRaises(CoreError):self.submit(bad)
        with self.assertRaises(c.ContractError):
            self.server.store.command('record_task',{'title':'forged'},student_pack=self.pack)
        self.assertEqual(tasks._row(self.server.store.conn,self.task['task_id'])['version'],1)
    def test_success_replay_does_not_refresh_key_or_pin_and_changed_intent_conflicts(self):
        self.start()
        p=self.proposal(self.source());self.assertTrue(self.submit(p)['applied'])
        changed=copy.deepcopy(p);changed['effects'][0]['args']['expected_version']=2
        changed['expected_versions'][0]['version']=2
        changed['proposal_hash']=c.interpretation_proposal_hash(changed)
        self.assertEqual(self.submit(changed)['reason'],'idempotency_conflict')
        self.assertEqual(self.server.services.student_deadline.student_pack['deadline_bindings'][0]['authority_task_version'],1)
    def test_unknown_mapping_and_manual_ics_partial_evidence_fail_closed(self):
        self.start()
        for role in ('manual','ics'):
            ref=self.source(data=dict(due_at='2026-10-15',deadline_role=role,deadline_audience='global'))
            self.assertEqual(self.submit(self.proposal(ref))['reason'],'school_source_authority_unavailable')
        svc=self.server.services.student_deadline
        ref=self.source()
        for field in ('term_ref','cohort_ref'):
            svc.student_pack['deadline_bindings'][0]['school_ref'][field]=None
            self.assertEqual(self.submit(self.proposal(ref))['reason'],'deadline_mapping_unresolved')
            svc.student_pack['deadline_bindings'][0]['school_ref'][field]=self.school[field]
        svc.student_pack['deadline_bindings'][0]['deadline_authority']='unknown'
        self.assertEqual(self.submit(self.proposal(ref))['reason'],'deadline_mapping_unresolved')
        svc.student_pack['deadline_bindings'][0]['deadline_authority']='lms'
        ref=self.source(data=dict(due_at='2026-10-15',deadline_role='lms',deadline_audience='global',coverage_gaps=['partial']))
        self.assertEqual(self.submit(self.proposal(ref))['reason'],'school_evidence_unresolved')
        self.assertEqual(tasks._row(self.server.store.conn,self.task['task_id'])['version'],1)


class StudentDeadlineEntryCompositionTest(unittest.TestCase):
    def setUp(self):
        from core.tests.test_student_admin_wiring import CompositionRuntime
        temp=tempfile.TemporaryDirectory(prefix='d18-dc-',dir='/tmp');self.addCleanup(temp.cleanup)
        self.runtime=CompositionRuntime(Path(temp.name)/'r');self.addCleanup(self.runtime.close)
        runtime=self.runtime;runtime.configure_native()
        # Both in-process and subprocess entries adopt this fixture's seeded DB.
        runtime.environ['ASSISTHUB_MEMORY_ADOPT_CURRENT']='1'
        with Store(runtime.config['core']['db'],runtime.config['core']['blobs']) as store:
            self.task=store.command('record_task',dict(title='Essay',due='2026-10-10'),NOW)['task']
        runtime.pack['school_grants']['school']=dict(owner_ref='legacy',scope='shared',operations=['submit_student_deadline'],
            **{k:runtime.school[k] for k in ('site_ref','account_ref')})
        runtime.pack['deadline_bindings']=[dict(school_selector='school',school_ref=runtime.school,task_id=self.task['task_id'],
                                              deadline_authority='lms',authority_task_version=self.task['version'])]
        runtime.save_config()
    def signed_deadline(self,runtime,selector='school',event_id='deadline-entry'):
        args=dict(school_selector=selector,task_id=self.task['task_id'])
        credential=runtime.signed('submit_student_deadline',args,'/student deadline '+selector+' '+self.task['task_id'],event_id)
        return args,credential
    def deadline(self,runtime,**kwargs):
        from adapters.secretary_school.broker import BrokerClient
        args,credential=self.signed_deadline(runtime,**kwargs)
        return BrokerClient(runtime.config['broker_socket'],timeout=15).call_sync('submit_student_deadline',args,credential)
    def verify_native(self,runtime,result):
        import hashlib,json
        from adapters.secretary_school.identity import SchoolObjectRef
        self.assertTrue(result['applied'],result)
        task=runtime.rows('SELECT * FROM tasks WHERE task_id=?',(self.task['task_id'],))[0]
        self.assertEqual((task['due_at'],task['version']),('2026-10-15T04:00:00+00:00',2))
        records=runtime.native_records();self.assertEqual(len(records),1)
        native=records[0];ref=SchoolObjectRef.from_dict(runtime.school).to_moodle_ref()
        self.assertEqual(native['request']['params'],dict(object_ref=ref,freshness='current'))
        self.assertEqual(native['response']['outcome'],'ok',native)
        repository=Path(__file__).resolve().parents[2]
        for name,file in (('native_entry','wire_cli.mjs'),('native_assignment','assignment.mjs'),('native_content','content.mjs')):
            self.assertEqual(Path(native[name]).resolve(),repository/'attendance/moodle/gateway'/file)
        bundle=native['response']['data']['content']
        self.assertEqual(native['response']['coverage_gaps'],[])
        self.assertIs(bundle['coverage']['complete_within_scope'],True)
        self.assertEqual(bundle['missing_items'],[])
        self.assertEqual(bundle['assignment_ref'],dict(ref,kind='assignment',object_id=101))
        date=next(part for part in bundle['components'] if part['name']=='dates')
        self.assertEqual(date['status'],'fetched')
        evidence=date['evidence_refs'][0]
        self.assertEqual(evidence['source_ref'],ref)
        self.assertEqual((evidence['cmid'],evidence['module_instance_id']),(71,101))
        rows=runtime.rows("SELECT e.*,r.receipt_id FROM source_events e JOIN receipts r ON r.event_id=e.id WHERE e.kind='school_observation'")
        self.assertEqual(len(rows),1)
        row=rows[0];payload=json.loads(row['payload_json']);observation=payload['school_observation']
        self.assertEqual((observation['ref'],observation['source_ref']),(runtime.school,ref))
        self.assertEqual(payload['coverage_gaps'],[])
        self.assertEqual(c.content_hash(payload),row['content_hash'])
        current=runtime.rows('SELECT id FROM source_event_latest WHERE source=? AND idempotency_key=?',(row['source'],row['idempotency_key']))[0]
        self.assertEqual(current['id'],row['id'])
        material=observation['material_refs'][0]
        self.assertEqual((material['kind'],material['mime'],material['source_ref']),('web_snapshot','text/html',ref))
        self.assertEqual(material['sha256'],evidence['sha256'])
        self.assertEqual(material['blob_ref'],'blob:'+material['sha256'])
        durable=(Path(runtime.config['core']['blobs'])/material['sha256']).read_bytes()
        self.assertEqual(hashlib.sha256(durable).hexdigest(),material['sha256'])
        self.assertIn(b'2026-10-15T04:00:00Z',durable)
        self.assertEqual(runtime.count('interpretation_receipts'),1)
        print('D18_NATIVE_CONFIRMED '+json.dumps(dict(native=native,school_receipt=row['receipt_id'],school_ref=observation['ref'],material=material,apply_receipt=result,task_version=task['version'])),flush=True)
    def test_actual_default_runtime_signed_deadline_has_source_provider(self):
        from adapters.secretary_school.provider import MoodleProvider
        with self.runtime as runtime:
            self.assertIs(runtime.broker.server.broker.student.provider_factory,MoodleProvider)
            result=self.deadline(runtime);self.verify_native(runtime,result)
            before=runtime.count('task_events')
            self.assertEqual(self.deadline(runtime),result)
            self.assertEqual((runtime.count('task_events'),len(runtime.native_records())),(before,1))
            runtime.core.services.student_deadline.student_pack['school_grants']['school']['operations']=[]
            denied=self.deadline(runtime)
            self.assertEqual(denied['reason'],'student_deadline_unconfigured',denied)
            self.assertEqual(runtime.count('task_events'),before)
    def test_actual_runtime_broker_deadline_native_same_json_main_mail_replay_and_denials(self):
        from core.tests.test_student_admin_wiring import CompositionGoogle,AdminModel,composition_mail_cli
        from core.tests.test_mail_interpretation_wiring import message
        from adapters.secretary_school.broker import BrokerClient
        runtime=self.runtime;runtime.start_entry()
        result=self.deadline(runtime);self.verify_native(runtime,result)
        args,credential=runtime.signed_create()
        created=BrokerClient(runtime.config['broker_socket'],timeout=5).call_sync('create_admin_case',args,credential)
        self.assertTrue(created['applied'],created);self.assertEqual(runtime.count('cases'),1)
        case_id=created['case']['case_id'];text='Visa application has been granted.'
        msg=message(text,'same-json');msg['payload']['headers'][1]['value']='Visa application'
        google=CompositionGoogle(msg);self.addCleanup(google.close)
        model=AdminModel(dict(case_id=case_id,phase='decided',outcome='granted'),dict(phase=text,outcome=text),'decision')
        code,logs=composition_mail_cli(runtime,google,model)
        self.assertEqual(code,0,logs)
        self.assertEqual((logs[0]['backfill']['read'],logs[0]['backfill']['core_failed']),(1,0),logs)
        self.assertEqual(runtime.view(case_id)['case']['outcome'],'granted')
        self.assertEqual(runtime.rows("SELECT count(*) AS n FROM source_events WHERE kind='email_semantic'")[0]['n'],1)
        self.assertEqual(runtime.count('usage_ledger'),1)
        edited=runtime.public.tool('reschedule_task',dict(task_id=self.task['task_id'],due='2026-10-20',expected_version=2))
        self.assertEqual(edited['status'],'ok',edited)
        self.assertEqual(self.deadline(runtime),result)
        self.assertEqual(len(runtime.native_records()),1)
        self.assertEqual(runtime.rows('SELECT due_at,version FROM tasks WHERE task_id=?',(self.task['task_id'],))[0],dict(due_at='2026-10-20',version=3))
        before=runtime.count('task_events')
        self.assertEqual(self.deadline(runtime,event_id='fresh-stale')['reason'],'student_deadline_authority_stale')
        self.assertFalse(self.deadline(runtime,selector='missing',event_id='missing')['applied'])
        # Actual signed expiry, with a synthetic issuance time; verifier is real.
        import time
        runtime.signer.clock=lambda:time.time()-301
        args,credential=self.signed_deadline(runtime,event_id='expired')
        expired=BrokerClient(runtime.config['broker_socket'],timeout=5).call_sync('submit_student_deadline',args,credential)
        self.assertEqual(expired['status'],'failed')
        self.assertEqual(runtime.count('task_events'),before)
        self.assertEqual(len(runtime.native_records()),1)
    def test_actual_default_native_partial_unknown_do_not_write_task(self):
        with self.runtime as runtime:
            for mode in ('partial','unknown'):
                with self.subTest(mode=mode):
                    runtime.private(runtime.native_mode,mode.encode())
                    result=self.deadline(runtime,event_id=mode)
                    self.assertFalse(result['applied'],result)
                    self.assertEqual(result['reason'],'source_coverage_incomplete')
                    # Verify the intended native source was actually read.
                    # A missing parser must not satisfy these denial cases.
                    records=runtime.native_records()
                    self.assertEqual(len(records),1 if mode=='partial' else 2)
                    response=records[-1]['response']
                    bundle=response['data']['content']
                    dates=next(part for part in bundle['components'] if part['name']=='dates')
                    self.assertEqual(dates['status'],'fetched')
                    if mode=='partial':
                        self.assertEqual(response['outcome'],'partial')
                        self.assertIs(bundle['coverage']['complete_within_scope'],False)
                        self.assertIn(dict(name='introattachment:asset:1',status='inaccessible'),bundle['missing_items'])
                    else:
                        self.assertEqual(response['outcome'],'ok')
                        self.assertIs(bundle['coverage']['complete_within_scope'],True)
                        self.assertEqual(bundle['missing_items'],[])
                        self.assertIsNone(dates['data']['due']['value'])
                    self.assertEqual(runtime.rows('SELECT due_at,version FROM tasks WHERE task_id=?',(self.task['task_id'],))[0],dict(due_at='2026-10-10',version=1))
                    self.assertEqual(runtime.count('interpretation_receipts'),0)
