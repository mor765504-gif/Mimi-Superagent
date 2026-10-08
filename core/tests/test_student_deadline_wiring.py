"""D18 Core-owned Student wiring; synthetic sources and real AF_UNIX."""
import copy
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
        self.public,self.host = CoreClient(self.root/'c.sock'),CoreClient(self.root/'h.sock')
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
                    self.public,self.host=CoreClient(self.root/'c.sock'),CoreClient(self.root/'h.sock')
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
        runtime=self.runtime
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
    def test_actual_default_runtime_signed_deadline_has_source_provider(self):
        with self.runtime as runtime:
            args,credential=self.signed_deadline(runtime)
            result=runtime.wire('submit_student_deadline',args,credential)
            self.assertTrue(result['applied'],result)
            self.assertEqual(tasks._row(runtime.core.store.conn,self.task['task_id'])['due_at'],'2026-10-15')
    def test_actual_runtime_broker_deadline_provider_boundary_one_effect_and_denials(self):
        from adapters.secretary_school import provider
        from adapters.secretary_school.identity import SchoolObjectRef
        fixture=self
        class DeadlineProvider:
            # Only the remote Moodle observation boundary is synthetic. The
            # real assembly/ingest/source pin/Core apply path remains intact.
            def __init__(self,port,**identity):
                self.port=port
                fixture.assertEqual((identity['site_ref'],identity['account_ref']),
                                    (fixture.runtime.school['site_ref'],fixture.runtime.school['account_ref']))
            def read_deadlines(self,course):
                fixture.assertEqual(course,42)
                ref=SchoolObjectRef.from_dict(fixture.runtime.school)
                obs=provider.SchoolObservation(ref,'assignment',ref.to_moodle_ref(),'1',
                    dict(due_at='2026-10-15',deadline_role='lms',deadline_audience='cohort'))
                return provider.SchoolRead('ok',(obs,))
        with patch.object(provider,'MoodleProvider',DeadlineProvider),self.runtime as runtime:
            args,credential=self.signed_deadline(runtime)
            result=runtime.wire('submit_student_deadline',args,credential)
            self.assertTrue(result['applied'],result)
            self.assertEqual(tasks._row(runtime.core.store.conn,self.task['task_id'])['due_at'],'2026-10-15')
            self.assertEqual(runtime.count('interpretation_receipts'),1)
            # Same signed upstream event with a fresh nonce replays the original
            # proposal/CAS, despite the now changed task version.
            args,credential=self.signed_deadline(runtime)
            self.assertEqual(runtime.wire('submit_student_deadline',args,credential),result)
            self.assertEqual(runtime.count('interpretation_receipts'),1)
            before=runtime.count('task_events')
            args,credential=self.signed_deadline(runtime,selector='missing',event_id='missing')
            self.assertFalse(runtime.wire('submit_student_deadline',args,credential)['applied'])
            # Fresh event cannot bypass stale pinned authority.
            args,credential=self.signed_deadline(runtime,event_id='fresh-stale')
            self.assertEqual(runtime.wire('submit_student_deadline',args,credential)['reason'],'student_deadline_authority_stale')
            grant=runtime.broker.server.broker.student.deadlines['school'].grant
            grant['operations'].remove('submit_student_deadline')
            args,credential=self.signed_deadline(runtime,event_id='revoked')
            self.assertEqual(runtime.wire('submit_student_deadline',args,credential)['reason'],'student_grant_denied')
            self.assertEqual(runtime.count('task_events'),before)
            self.assertEqual({k:runtime.core.moodle_gateway.host[k] for k in ('site_ref','account_ref')},
                             {k:runtime.school[k] for k in ('site_ref','account_ref')})
            # SAME private runtime JSON also drives signed creation and the
            # actual S CLI. No separately assembled Core/Case/writer is used.
            from core.tests.test_student_admin_wiring import CompositionGoogle,AdminModel,composition_mail_cli
            from core.tests.test_mail_interpretation_wiring import message
            created=runtime.create_wire();self.assertTrue(created['applied'],created)
            case_id=created['case']['case_id'];text='Visa application has been granted.'
            msg=message(text,'same-json');msg['payload']['headers'][1]['value']='Visa application'
            google=CompositionGoogle(msg);self.addCleanup(google.close)
            model=AdminModel(dict(case_id=case_id,phase='decided',outcome='granted'),dict(phase=text,outcome=text),'decision')
            code,logs=composition_mail_cli(runtime,google,model)
            self.assertEqual(code,0,logs)
            self.assertEqual((logs[0]['backfill']['read'],logs[0]['backfill']['core_failed']),(1,0),logs)
            self.assertEqual(runtime.view(case_id)['case']['outcome'],'granted')
            self.assertEqual(runtime.rows("SELECT count(*) AS n FROM source_events WHERE kind='email_semantic'")[0]['n'],1)
            self.assertEqual(runtime.count('receipts'),2)  # one Moodle + one final mail
