"""D18 finite host admin writer, signed creation and actual Watcher source chain."""
import tempfile
import unittest
from pathlib import Path
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient, CoreError


class StudentAdminRouteTest(unittest.TestCase):
    def test_unconfigured_host_route_is_registered_and_public_channel_denied(self):
        with tempfile.TemporaryDirectory(prefix='d18-a-') as temp:
            root=Path(temp)
            with CoreServer(root/'db',root/'blobs',root/'c.sock',host_socket_path=root/'h.sock',service_scopes={}):
                for socket,code in [('h.sock','SERVICE_UNAVAILABLE'),('c.sock','SERVICE_REJECTED')]:
                    with self.subTest(socket=socket),self.assertRaises(CoreError) as denied:
                        CoreClient(root/socket).service('student_admin','read_admin_case',{'case_id':'missing'},scope='admin')
                    self.assertEqual(denied.exception.code,code)

import copy
import hashlib
import json
from unittest.mock import patch
from assisthub_core import contracts as c, case_persistence, tasks, waiting
from assisthub_core.core_protocol import OPS
from assisthub_core.service_host import SERVICE_OPS, HOST_ONLY_OPS
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.secretary_school.school_commands import parse_command
from adapters.secretary_school.core_port import student_create_request_key
from adapters.google_sources import gmail, watch, mail_processing, semantic_mail
from core.tests.test_mail_interpretation_wiring import NOW, ACCOUNT, SyntheticGoogle, message
from assisthub_core.usage.normalize import from_generic_usage


class NarrowVerifier:
    """TEST-ONLY exact future U wrapper; raw frozen U runtime has no method."""
    def __init__(self, verifier): self.verifier=verifier
    def verify_create_intent(self, credential, *, admin_selector, kind, subject):
        intent=dict(admin_selector=admin_selector,kind=kind,subject=subject)
        event=self.verifier.verify(credential,'create_admin_case',intent,consume=False)
        if parse_command(event['text'])!=('create_admin_case',intent):raise ValueError('intent_mismatch')
        return event


class AdminModel:
    model='offline-fixture'
    def __init__(self, fact, quotes, event='status_update'):
        self.fact,self.quotes,self.event,self.calls=fact,quotes,event,[]
    def json_chat(self, system, user, subsystem):
        self.calls.append(json.loads(user))
        prompt=self.calls[-1]
        raw=dict(fact=self.fact,event_kind=self.event,coverage=dict.fromkeys(
            ('complete','thread_complete','attachments_complete','scope_resolved'),True),
            evidence=[dict(field=k,quote=v,message_id=prompt['current_message']['message_id']) for k,v in self.quotes.items()],unresolved=[])
        usage=from_generic_usage(dict(input_tokens=1,output_tokens=1),attempt_id='d18-'+prompt['current_message']['message_id'],
            subsystem=subsystem,provider='fixture',requested_model=self.model,started_at=NOW.isoformat())
        return raw,usage


class StudentAdminWiringTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='d18-admin-')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.clock=[1000]
        self.signer=TurnSigner(b'x'*32,owner='owner',chat='chat',clock=lambda:self.clock[0])
        self.auth=TurnVerifier(b'x'*32,owner='owner',chat='chat',clock=lambda:self.clock[0])
        self.wrapper=NarrowVerifier(self.auth)
        self.pack=dict(checkpoint_dir=str(self.root/'student-checkpoints'),school_grants={},deadline_bindings=[],
            admin_grants={'admin':dict(owner_ref='legacy',scope='shared',operations=sorted(c_op for c_op in (
                'read_admin_case','create_admin_case','set_admin_phase','request_admin_supplement','decide_admin_case','close_admin_case')),
                mail_account_ref=ACCOUNT)})
        self.server=None
        self.addCleanup(self.close)
        self.start()
        self.case=self.create()['case']
    def start(self, verifier=None, pack=None):
        self.server=CoreServer(self.root/'db',self.root/'blobs',self.root/'c.sock',host_socket_path=self.root/'h.sock',
            service_scopes={},student_pack=pack or self.pack,student_turn_verifier=verifier or self.wrapper)
        self.server.start()
        self.public,self.host=CoreClient(self.root/'c.sock'),CoreClient(self.root/'h.sock')
    def close(self):
        if self.server:
            self.server.stop();self.server=None
    def command(self, operation, args, *, client=None, selector='admin'):
        return (client or self.host).service('student_admin',operation,args,scope=selector)
    def credential(self, *, subject='Visa application', selector='admin', event_id='upstream-1', text=None, signer=None):
        intent=dict(admin_selector=selector,kind='admin',subject=subject)
        event=dict(sender='owner',chat='chat',profile='secretary-school',event_id=event_id,
            text=text or '/student case create '+selector+' '+json.dumps(dict(kind='admin',subject=subject)))
        return event,(signer or self.signer).issue(event,'create_admin_case',intent)
    def create(self, **kwargs):
        _,credential=self.credential(**kwargs)
        return self.command('create_admin_case',dict(kind='admin',subject=kwargs.get('subject','Visa application'),credential=credential))
    def view(self):return self.command('read_admin_case',dict(case_id=self.case['case_id']))
    def count(self, table):return self.server.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
    def counts(self):return tuple(self.count(t) for t in ('cases','case_events','context_items','context_events','case_relations','tasks','task_events','waiting','waiting_events','receipts'))
    def denied(self, operation, args, *, code='BAD_REQUEST', **kwargs):
        with self.assertRaises(CoreError) as denied:self.command(operation,args,**kwargs)
        self.assertEqual(denied.exception.code,code)
        return str(denied.exception)
    def wire(self, receipt_id, **fields):
        view=self.view()
        return dict(case_id=self.case['case_id'],expected_case_version=view['case']['version'],
                    expected_phase_version=view['phase_context']['version'] if view['phase_context'] else 0,receipt_id=receipt_id,**fields)
    def produce(self, phase, *, mid='m', outcome='granted', counterparty='visa office', before=None):
        texts={'preparing':'Visa application office is preparing the application.','submitted':'Visa application has been submitted.',
            'acknowledged':'Visa application has been acknowledged.','processing':'Visa application is under review.',
            'needs_more':'Visa application needs more documents. Please provide a passport scan to the '+counterparty+'.',
            'decided':'Visa application has been '+outcome+'.','closed':'Visa application has been closed.'}
        text=texts[phase]
        msg=message(text,mid)
        msg['payload']['headers'][1]['value']='Visa application'
        fixture=SyntheticGoogle(msg)
        self.addCleanup(fixture.close)
        fact=dict(case_id=self.case['case_id'],phase=phase)
        quotes=dict(phase=text)
        if phase=='decided':fact['outcome']=outcome;quotes['outcome']=text
        if phase=='needs_more':
            fact.update(supplement_title='passport scan',counterparty=counterparty)
            quotes.update(supplement_title='passport scan',counterparty=counterparty)
        model=AdminModel(fact,quotes,{'decided':'decision','submitted':'delivery','acknowledged':'acknowledgement','needs_more':'needs_more'}.get(phase,'status_update'))
        # Real CoreClient for Case reads, ingest, usage and privileged dispatch.
        watcher=watch.Watcher(fixture.api,self.public,watch.State(self.root/('state-'+mid+'.json')),model,now=lambda:NOW,
            account=lambda:watch.account_scope(fixture.api),semantic_core=self.host,student_pack=self.pack,admin_selector='admin',
            checkpoints=mail_processing.Checkpoints(self.root/('mail-'+mid)))
        if before:before(watcher)
        with patch.object(gmail,'API',fixture.base+'/gmail/v1/users/me'):
            result=watcher.read_university([mid])
        self.last_watcher,self.last_model,self.last_fixture=watcher,model,fixture
        return result
    def test_real_signed_create_stable_event_replay_and_expiry(self):
        event,credential=self.credential()
        # Existing broker consumed nonce already; Core must not consume twice.
        self.auth.verify(credential,'create_admin_case',dict(admin_selector='admin',kind='admin',subject='Visa application'))
        again=self.command('create_admin_case',dict(kind='admin',subject='Visa application',credential=credential))
        self.assertEqual(again['case']['case_id'],self.case['case_id'])
        self.assertEqual(self.server.store.conn.execute('SELECT request_key FROM case_events ORDER BY rowid LIMIT 1').fetchone()[0],
            student_create_request_key('legacy','shared',event,'admin','Visa application'))
        self.clock[0]+=301
        self.denied('create_admin_case',dict(kind='admin',subject='Visa application',credential=credential),code='SERVICE_REJECTED')
        self.assertEqual(self.create()['case']['case_id'],self.case['case_id'])
        self.assertEqual(self.count('cases'),1)
    def test_signed_exact_intent_selector_tamper_and_raw_verifier_refuse(self):
        _,credential=self.credential(selector='other')
        self.denied('create_admin_case',dict(kind='admin',subject='Visa application',credential=credential),code='SERVICE_REJECTED')
        for text in ('/student case create admin '+json.dumps(dict(kind='admin',subject='different')), 'quoted command'):
            self.denied('create_admin_case',dict(kind='admin',subject='Visa application',credential=self.credential(text=text)[1]),code='SERVICE_REJECTED')
        tampered=copy.deepcopy(self.credential()[1]);tampered['claims']['event']['event_id']='forged'
        self.denied('create_admin_case',dict(kind='admin',subject='Visa application',credential=tampered),code='SERVICE_REJECTED')
        self.server.services.student_admin.verifier=self.auth
        self.denied('create_admin_case',dict(kind='admin',subject='Visa application',credential=self.credential()[1]),code='SERVICE_REJECTED')
        self.assertEqual(self.count('cases'),1)
    def test_invalid_returned_verified_event_fields_and_nonlegacy_owner_binding(self):
        class Broken:
            def __init__(self,event):self.event=event
            def verify_create_intent(self,*a,**kw):return self.event
        event=self.credential()[0]
        for field in ('sender','chat','profile','event_id'):
            broken=dict(event);broken.pop(field)
            self.server.services.student_admin.verifier=Broken(broken)
            self.denied('create_admin_case',dict(kind='admin',subject='Visa application',credential={}))
        self.server.services.student_admin.verifier=self.wrapper
        self.server.services.student_admin.student_pack['admin_grants']['admin'].update(owner_ref='other',scope='private')
        self.assertEqual(self.create()['reason'],'authority_unavailable')
    def test_hostonly_finite_operations_and_no_public_tools(self):
        for registry in (OPS,SERVICE_OPS,HOST_ONLY_OPS):self.assertIn('student_admin',registry)
        for op,args in [('read_admin_case',{'case_id':self.case['case_id']}),('create_admin_case',dict(kind='admin',subject='Visa application',credential=self.credential()[1]))]:
            self.denied(op,args,client=self.public,code='SERVICE_REJECTED')
            self.denied(op,args,selector='missing',code='SERVICE_UNAVAILABLE')
        self.denied('execute',{})
        for field in ('owner_ref','scope','request_key','observation_ref','clock','now'):
            self.denied('read_admin_case',dict(case_id=self.case['case_id'],**{field:'forged'}))
        for name in ('student_admin','create_admin_case','submit_student_deadline'):
            self.assertNotIn(name,c.NAMED_TOOLS)
            with self.assertRaises(CoreError):self.public.tool(name,{})
    def test_actual_watcher_authenticated_fullthread_core_case_source_and_admin_writer(self):
        result=self.produce('decided')
        self.assertEqual((result['read'],result['items'],result['core_failed']),(1,1,0),result)
        view=self.view()
        self.assertEqual((view['case']['outcome'],view['phase']),('granted','decided'))
        self.assertEqual(self.count('source_events'),1)
        self.assertEqual(self.count('receipts'),1)
        self.assertEqual(self.count('usage_ledger'),1)
        row=self.server.store.conn.execute('SELECT * FROM source_events').fetchone()
        payload=json.loads(row['payload_json'])
        self.assertEqual(payload['admin_observation'],dict(case_id=self.case['case_id'],phase='decided',outcome='granted'))
        self.assertTrue(all(payload['coverage'].values()))
        self.assertEqual(len(self.last_model.calls),1)
        self.assertIn(('POST','/token'),self.last_fixture.calls)
        for part in ('/profile','/messages/','/threads/'):
            self.assertTrue(any(part in path for method,path in self.last_fixture.calls if method=='GET'))
        slot=mail_processing.slot_of(ACCOUNT,'t','m')
        final=self.last_watcher.checkpoints.load_stage(self.last_watcher._receipt_key(slot))['payload']
        # Producer's local key intentionally differs from Core receipt-version parent.
        ref={k:row[k] for k in ('source','idempotency_key','version','content_hash')}
        identity=dict(binding=['legacy','shared'],operation='decide_admin_case',case_id=self.case['case_id'],observation_ref=ref)
        parent='student-admin:'+hashlib.sha256(c.canonical_json(identity).encode()).hexdigest()
        self.assertNotEqual(final['request_key'],parent)
        event=self.server.store.conn.execute("SELECT request_key FROM case_events WHERE command='update_case'").fetchone()
        self.assertEqual(event[0],c.derived_child_request_key(parent,3,owner_ref='legacy',scope='shared'))
    def source_only(self, phase, *, mid='source-only', **kwargs):
        operation={'needs_more':'request_admin_supplement','decided':'decide_admin_case','closed':'close_admin_case'}.get(phase,'set_admin_phase')
        grant=self.server.services.student_admin.student_pack['admin_grants']['admin']
        grant['operations'].remove(operation)
        try:
            result=self.produce(phase,mid=mid,**kwargs)
            self.assertEqual(result['core_failed'],1,result)
        finally:grant['operations'].append(operation)
        record=self.last_watcher.admin_checkpoints.load_stage(mail_processing.stage_key(
            mail_processing.slot_of(ACCOUNT,'t',mid),'verified',rule_version=semantic_mail.ADMIN_RULE_VERSION))['payload']
        self.assertIn('proposal',record)
        return record['proposal']['args']
    def test_all_phase_operations_supplement_decision_and_separate_closure(self):
        for phase in ('preparing','submitted','acknowledged','processing','needs_more'):
            with self.subTest(phase=phase):
                result=self.produce(phase,mid=phase)
                self.assertEqual((result['read'],result['core_failed']),(1,0),result)
                view=self.view()
                self.assertEqual(view['phase'],phase)
                self.assertEqual(view['case']['lifecycle'],'open')
                self.assertIsNone(view['case']['outcome'])
        self.assertEqual((self.count('tasks'),self.count('waiting')),(1,1))
        self.assertEqual(self.produce('decided',mid='decision')['read'],1)
        self.assertEqual(self.view()['case']['lifecycle'],'open')
        self.assertEqual(self.produce('closed',mid='closure')['read'],1)
        self.assertEqual((self.view()['case']['lifecycle'],self.view()['phase']),('closed','closed'))
        self.assertEqual(self.count('tasks'),1)
        self.assertEqual(self.server.store.conn.execute('SELECT status FROM tasks').fetchone()[0],'open')
    def test_current_grant_and_case_binding_before_replay(self):
        self.assertEqual(self.produce('decided')['read'],1)
        grant=self.server.services.student_admin.student_pack['admin_grants']['admin']
        grant['operations'].remove('create_admin_case')
        self.denied('create_admin_case',dict(kind='admin',subject='Visa application',credential=self.credential()[1]),code='SERVICE_REJECTED')
        grant['operations'].append('create_admin_case')
        grant.update(owner_ref='foreign',scope='private')
        self.assertEqual(self.view()['reason'],'authority_unavailable')
        self.assertEqual(self.create()['reason'],'authority_unavailable')
        self.assertEqual(self.count('cases'),1)
    def test_strict_case_phase_step_cas_and_conservative_original_retry(self):
        args=self.source_only('decided')
        before=self.counts()
        for field,value in [('expected_case_version',True),('expected_case_version','1'),('expected_phase_version',False),('expected_phase_version',-1)]:
            self.denied('decide_admin_case',{**args,field:value})
        self.assertEqual(self.command('decide_admin_case',{**args,'expected_phase_version':1})['reason'],'version_conflict')
        self.assertEqual(self.counts(),before)
        self.assertTrue(self.command('decide_admin_case',args)['applied'])
        after=self.counts()
        self.assertEqual(self.command('decide_admin_case',args)['reason'],'version_conflict')
        self.assertEqual(self.counts(),after)
        self.assertEqual(self.count('cases'),1)
    def test_ordinary_ingest_coverage_shape_cannot_grant_host_admission(self):
        args=self.source_only('decided')
        self.denied('decide_admin_case',args,client=self.public,code='SERVICE_REJECTED')
        self.denied('decide_admin_case',args,selector='missing',code='SERVICE_UNAVAILABLE')
        self.server.services.student_admin.student_pack['admin_grants']['admin']['operations'].remove('decide_admin_case')
        self.denied('decide_admin_case',args,code='SERVICE_REJECTED')
        self.assertIsNone(self.view()['case']['outcome'])
    def test_receipt_kind_mailbox_hash_coverage_fact_and_current_source_refuse(self):
        args=self.source_only('decided')
        stored=self.server.store.conn.execute('SELECT * FROM source_events').fetchone()
        payload=json.loads(stored['payload_json'])
        before=self.counts()[:-1]
        tests=[('manual','x','note',payload,'admin_source_authority_unavailable'),
            ('gmail','legacy-email','email',payload,'admin_source_authority_unavailable'),
            ('gmail','account:'+hashlib.sha256(b'other@example.invalid').hexdigest()+':semantic:m','email_semantic',payload,'admin_source_authority_unavailable')]
        for idx,(source,native,kind,body,reason) in enumerate(tests):
            receipt=self.public.ingest(c.make_envelope(source,native,kind,body,NOW.isoformat()))
            self.assertEqual(self.command('decide_admin_case',{**args,'receipt_id':receipt['receipt_id']})['reason'],reason)
        for idx,change in enumerate(('coverage','hash','case','phase','outcome','extra-fact','gaps')):
            body=copy.deepcopy(payload)
            if change=='coverage':body['coverage']['complete']=False
            if change=='hash':body['body_hash']='invalid'
            if change=='case':body['admin_observation']['case_id']='other'
            if change=='phase':body['admin_observation']['phase']='processing'
            if change=='outcome':body['admin_observation']['outcome']='rejected'
            if change=='extra-fact':body['admin_observation']['unresolved']=False
            if change=='gaps':body['coverage_gaps']=['partial']
            receipt=self.public.ingest(c.make_envelope('gmail',stored['source_event_id']+str(idx),'email_semantic',body,NOW.isoformat()))
            result=self.command('decide_admin_case',{**args,'receipt_id':receipt['receipt_id']})
            self.assertFalse(result['applied'],change)
        self.assertEqual(self.command('decide_admin_case',{**args,'receipt_id':'missing'})['reason'],'admin_source_not_found')
        body={**payload,'unresolved':['new current evidence']}
        self.public.ingest(c.make_envelope('gmail',stored['source_event_id'],'email_semantic',body,'2026-10-08T00:01:00Z'))
        self.assertEqual(self.command('decide_admin_case',args)['reason'],'stale_observation')
        self.assertEqual(self.counts()[:-1],before)
    def test_closure_requires_prior_decision_and_does_not_invent_it(self):
        args=self.source_only('closed')
        before=self.counts()
        self.assertEqual(self.command('close_admin_case',args)['reason'],'admin_decision_required')
        self.assertEqual(self.counts(),before)
        self.assertIsNone(self.view()['phase'])
    def test_late_supplement_refusal_rolls_back_phase_task_links_and_events(self):
        self.assertEqual(self.produce('needs_more',mid='first')['read'],1)
        view=self.view()
        steps={step['object_kind']:step['item'] for step in view['steps']}
        # Actual source is produced first while Core's operation grant is revoked;
        # avoid Watcher's legitimate mapping refusal, then exercise host rollback
        # with exact linked IDs and original CAS supplied on the finite wire.
        original=self.wire('pending')
        result=self.produce('needs_more',mid='second',counterparty='registrar')
        self.assertEqual(result['review'][0]['reason'],'admin_supplement_mapping_unresolved')
        record=self.last_watcher.admin_checkpoints.load_stage(mail_processing.stage_key(
            mail_processing.slot_of(ACCOUNT,'t','second'),'verified',rule_version=semantic_mail.ADMIN_RULE_VERSION))['payload']
        args={**original,'receipt_id':record['ingest']['receipt_id']}
        args.update(task_id=steps['task']['task_id'],expected_task_version=steps['task']['version'],
                    waiting_id=steps['waiting']['waiting_id'],expected_waiting_version=steps['waiting']['version'])
        before=self.counts()
        result=self.command('request_admin_supplement',args)
        self.assertEqual(result['reason'],'admin_counterparty_mismatch')
        self.assertEqual(self.counts(),before)
        self.assertEqual(tasks._row(self.server.store.conn,args['task_id']),steps['task'])
        self.assertEqual(self.view()['phase_context'],view['phase_context'])
        self.assertFalse(self.server.store.conn.in_transaction)
    def test_private_runtime_actual_core_constructor_has_frozen_raw_verifier_gate(self):
        import os
        from types import SimpleNamespace
        from adapters.secretary_school import core_runtime
        config=dict(source_root=str(Path(core_runtime.__file__).resolve().parents[2]),school_user='fixture',
            core_turn_key_file='synthetic-unused',owner='owner',chat='chat',student_pack=self.pack,
            release=dict(root=str(self.root/'release'),targets={},hermes_python='unused',hermes_source='unused',tools=[],scenario_command=['unused']),
            core=dict(db=str(self.root/'runtime.db'),blobs=str(self.root/'runtime-blobs'),socket=str(self.root/'r.sock'),host_socket=str(self.root/'rh.sock')),
            broker_socket=str(self.root/'broker.sock'),usage_spool=str(self.root/'runtime-usage'))
        with patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), \
             patch.object(core_runtime,'load_key',return_value=b'x'*32),patch.object(core_runtime,'HermesDiscovery'), \
             patch.object(core_runtime,'TrustedScenarioCommand'),patch.object(core_runtime,'release_factory',return_value=None), \
             patch('assisthub_core.skills_release.runtime.refresh_visibility'):
            core,broker=core_runtime.build_runtime(config,provider_env={})
        self.addCleanup(broker.stop)
        core.start();self.addCleanup(core.stop)
        self.assertIsInstance(core,CoreServer)
        self.assertIsInstance(core.services.student_admin.verifier,TurnVerifier)
        self.assertFalse(core.services.mail_interpretation.bindings)
        signer=TurnSigner(b'x'*32,owner='owner',chat='chat')
        event,credential=self.credential(signer=signer,event_id='runtime-gate')
        with self.assertRaises(CoreError) as refusal:
            CoreClient(config['core']['host_socket']).service('student_admin','create_admin_case',
                dict(kind='admin',subject='Visa application',credential=credential),scope='admin')
        self.assertIn('student_create_verifier_unconfigured',str(refusal.exception))
        self.assertEqual(core.store.conn.execute('SELECT count(*) FROM cases').fetchone()[0],0)
    def test_create_replay_rechecks_actual_case_authority_before_saved_receipt(self):
        # Deliberate negative corruption fixture on the ACTUAL persisted Case.
        # Normal schema FKs already prevent this reassignment; simulate damaged
        # imported state without a fake authority read or a successful mock.
        with self.server.store._lock:
            self.server.store.conn.execute('PRAGMA foreign_keys=OFF')
            try:
                self.server.store.conn.execute('BEGIN IMMEDIATE')
                self.server.store.conn.execute('UPDATE cases SET owner_ref=?,scope=? WHERE case_id=?',
                    ('foreign','private',self.case['case_id']))
                self.server.store.conn.execute('COMMIT')
            finally:
                if self.server.store.conn.in_transaction:self.server.store.conn.execute('ROLLBACK')
                self.server.store.conn.execute('PRAGMA foreign_keys=ON')
        before=self.count('case_events')
        self.assertEqual(self.create()['reason'],'authority_unavailable')
        self.assertEqual(self.view()['reason'],'authority_unavailable')
        self.assertEqual(self.count('case_events'),before)
