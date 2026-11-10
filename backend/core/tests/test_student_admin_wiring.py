from core.tests.authority_fixture import client_for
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
from adapters.secretary_school.tests.trusted_probe_fixture import system_probe_command
from adapters.google_sources import gmail, watch, mail_processing, semantic_mail
from core.tests.test_mail_interpretation_wiring import NOW, ACCOUNT, SyntheticGoogle, message
from assisthub_core.usage.normalize import from_generic_usage


class NarrowVerifier:
    """Test-only primitive fixture; composition uses U's accepted wrapper."""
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
        self.public,self.host=client_for(self.server),CoreClient(self.root/'h.sock')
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
    def test_generic_mail_targets_require_current_admin_context_source_binding(self):
        from assisthub_core import interpretation
        from core.tests.test_mail_interpretation_wiring import GRANT,envelope
        self.assertEqual(self.produce('needs_more')['items'],1)
        view=self.view();item=view['case']
        host=interpretation.MailInterpretationService(self.server.store,{'mail':dict(GRANT)},clock=lambda:NOW)
        def snapshot():
            return {t:[tuple(r) for r in self.server.store.conn.execute('SELECT * FROM '+t+' ORDER BY rowid')]
                for t in ('cases','case_events','tasks','task_events','waiting','waiting_events',
                          'context_items','context_events','case_relations','interpretation_receipts')}
        def apply(rid,kind,target,effect):
            return host.call('apply',dict(receipt_id=rid,expected_versions=[dict(object_kind=kind,
                object_id=target[kind+'_id'],version=target['version'])],effects=[effect]),'mail',privileged=True)
        case_effect=dict(type='update_case',args=dict(case_id=item['case_id'],outcome='granted'))
        wrong=message('Visa application has been granted.','cross-context');wrong['threadId']='other'
        rid=self.public.ingest(gmail.semantic_observation_envelope(wrong,dict(id='other',messages=[wrong]),
            NOW.isoformat(),account_ref=ACCOUNT))['receipt_id']
        before=snapshot()
        self.assertEqual(apply(rid,'case',item,case_effect)['reason'],'mail_target_authority_unresolved')
        self.assertEqual(snapshot(),before)
        rid=self.public.ingest(envelope('Visa application has been granted.',mid='context-good'))['receipt_id']
        ctx=view['phase_context']
        linked=host.call('apply',dict(receipt_id=rid,expected_versions=[
            dict(object_kind=kind,object_id=target[kind+'_id'],version=target['version'])
            for kind,target in (('case',item),('context',ctx))],effects=[dict(type='link_case',args=dict(
                case_id=item['case_id'],object_kind='context',object_id=ctx['context_id'],
                relation_type='support',source_ref=ctx['source_ref']))]),'mail',privileged=True)
        self.assertTrue(linked['applied'],linked)
        # A separate source gives the decision its own immutable intent/key.
        rid=self.public.ingest(envelope('Visa application has been granted.',mid='case-good'))['receipt_id']
        self.assertTrue(apply(rid,'case',item,case_effect)['applied'])
        # The admin-created Task has no interpretation creation receipt. Its
        # actual current phase/step provenance must survive a Core restart.
        step=next(s['item'] for s in view['steps'] if s['object_kind']=='task')
        self.close();self.start()
        host=interpretation.MailInterpretationService(self.server.store,{'mail':dict(GRANT)},clock=lambda:NOW)
        rid=self.public.ingest(envelope('Passport scan delivered.',mid='step-good'))['receipt_id']
        self.assertTrue(apply(rid,'task',step,dict(type='complete_task',args=dict(task_id=step['task_id'])))['applied'])
        wait=next(s['item'] for s in view['steps'] if s['object_kind']=='waiting')
        ctx=view['phase_context']
        result=self.server.store.command('close_context',dict(subject_key=ctx['subject_key'],expected_version=ctx['version']),NOW)
        self.assertTrue(result['applied'])
        rid=self.public.ingest(envelope('Visa application completed.',mid='archived-phase'))['receipt_id']
        before=snapshot()
        effect=dict(type='update_waiting',args=dict(waiting_id=wait['waiting_id'],status='done'))
        self.assertEqual(apply(rid,'waiting',wait,effect)['reason'],'mail_target_authority_unresolved')
        self.assertEqual(snapshot(),before)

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
    def test_private_runtime_actual_build_has_accepted_wrapper_mail_and_gateway(self):
        from adapters.secretary_school.core_runtime import StudentCreateIntentVerifier
        with CompositionRuntime(self.root/'runtime') as runtime:
            self.assertIsInstance(runtime.core,CoreServer)
            self.assertIsInstance(runtime.core.services.student_admin.verifier,StudentCreateIntentVerifier)
            self.assertIs(runtime.core.services.student_admin.verifier._verifier,runtime.broker.server.broker.verifier)
            self.assertEqual(runtime.core.services.mail_interpretation.bindings,runtime.mail_bindings)
            self.assertEqual({k:runtime.core.moodle_gateway.host[k] for k in ('site_ref','account_ref')},
                             {k:runtime.school[k] for k in ('site_ref','account_ref')})
            created=runtime.create_wire()
            self.assertTrue(created['applied'],created)
            self.assertEqual(runtime.create_wire()['case']['case_id'],created['case']['case_id'])
            self.assertEqual(runtime.count('cases'),1)
            args=dict(kind='admin',subject='Visa application',credential=runtime.signed_create()[1])
            for client,selector in ((runtime.public,'admin'),(runtime.host,'missing')):
                with self.assertRaises(CoreError):
                    client.service('student_admin','create_admin_case',args,scope=selector)
            runtime.core.services.student_admin.student_pack['admin_grants']['admin']['operations'].remove('create_admin_case')
            with self.assertRaises(CoreError):
                runtime.host.service('student_admin','create_admin_case',args,scope='admin')
            self.assertEqual(runtime.count('cases'),1)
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

# Reproducible composition fixture: real private configuration/key loaders,
# runtime/build, Core/Broker listeners and writers. Only the distinct OS user
# and peer-UID boundary are mapped to this test process; no ACLs are changed.
import contextlib
import io
import os
import socket
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from threading import Thread


@contextlib.contextmanager
def native_runtime_boundary(entry):
    """Real Node JSONL/G3 with only its offline lower transport selected."""
    if entry is None:
        yield
        return
    from adapters.moodle_gateway import runtime as gateway_runtime
    original=gateway_runtime.RuntimeNodeClient
    class OfflineNative(original):
        def __init__(self,argv,**kwargs):
            # Production filters parser hooks from node_env. This existing
            # read-only parse5 resolution hook belongs only to the fixture.
            kwargs['env']=dict(kwargs.get('env') or {},NODE_OPTIONS=os.environ.get('NODE_OPTIONS',''))
            super().__init__(['node',str(entry)],**kwargs)
    with patch.object(gateway_runtime,'RuntimeNodeClient',OfflineNative):
        yield


class CompositionRuntime:
    def __init__(self, root):
        from adapters.secretary_school import core_runtime
        self.root=Path(root).resolve()
        self.root.mkdir(parents=True,mode=0o700)
        self.core=self.broker=self.process=None
        self.native_entry=None
        self.stack=contextlib.ExitStack()
        self.school=dict(site_ref='fixture-site',account_ref='fixture-student',term_ref='T2',
                         course_ref=42,kind='course_module',object_id=81,cohort_ref='B')
        self.pack=dict(checkpoint_dir=str(self.root/'student-checkpoints'),school_grants={},deadline_bindings=[],
            admin_grants={'admin':dict(owner_ref='legacy',scope='shared',mail_account_ref=ACCOUNT,
                operations=['read_admin_case','create_admin_case','set_admin_phase','request_admin_supplement',
                            'decide_admin_case','close_admin_case'])})
        self.mail_bindings={'mail-reader':dict(owner_ref='legacy',scope='shared',account_ref=ACCOUNT,read=True,write=True)}
        self.config=dict(source_root=str(Path(core_runtime.__file__).resolve().parents[2]),school_user='fixture',
            core_turn_key_file=str(self.root/'turn.key'),owner='owner',chat='chat',student_pack=self.pack,
            provider_env_file=str(self.root/'provider.env'),
            release=dict(root=str(self.root/'release'),targets={},hermes_python=sys.executable,
                         hermes_source=str(self.root/'unused-hermes'),tools=[],scenario_command=system_probe_command('true')),
            core=dict(db=str(self.root/'db'),blobs=str(self.root/'blobs'),socket=str(self.root/'c.sock'),host_socket=str(self.root/'h.sock')),
            moodle_gateway=dict(owner_ref='owner',chat_ref='chat',site_ref=self.school['site_ref'],account_ref=self.school['account_ref'],
                delivery_binding=None,spool_dir=str(self.root/'spool'),limits={'max_file_bytes':1024}),
            broker_socket=str(self.root/'b.sock'),usage_spool=str(self.root/'usage'))
        self.config_path=self.root/'runtime.json'
        self.private(self.root/'turn.key',b'x'*32)
        self.private(self.root/'provider.env',b'# no external provider credentials\n')
        self.private(self.root/'mail.json',json.dumps(self.mail_bindings).encode())
        self.private(self.root/'unused-auth.json',b'{}')
        (self.root/'staging').mkdir(mode=0o700)
        (self.root/'home').mkdir(mode=0o700)
        (self.root/'release').mkdir(mode=0o700)
        self.save_config()
        self.environ=dict(HOME=str(self.root/'home'),PATH=os.environ.get('PATH','/usr/bin:/bin'),
            PYTHONPATH='.:core',PYTHONDONTWRITEBYTECODE='1',
            ASSISTHUB_MAIL_BINDINGS_FILE=str(self.root/'mail.json'),
            ASSISTHUB_MATERIAL_STAGING_DIR=str(self.root/'staging'),MOODLE_GATEWAY_AUTH_STATE_REF=str(self.root/'unused-auth.json'),
            ASSISTHUB_CORE_SOCKET=self.config['core']['socket'],ASSISTHUB_CORE_HOST_SOCKET=self.config['core']['host_socket'],
            ASSISTHUB_MAIL_STATE=str(self.root/'mail-state'/'state.json'))
        self.signer=TurnSigner(b'x'*32,owner='owner',chat='chat')
        self.public=CoreClient(self.config['core']['socket'])
        self.host=CoreClient(self.config['core']['host_socket'])
    @staticmethod
    def private(path,data):
        Path(path).write_bytes(data);Path(path).chmod(0o600)
    def save_config(self):self.private(self.config_path,json.dumps(self.config).encode())
    def configure_native(self):
        self.school.update(site_ref='synthetic-site',account_ref='synthetic-account',course_ref=41,object_id=71)
        self.config['moodle_gateway'].update(site_ref=self.school['site_ref'],account_ref=self.school['account_ref'])
        self.native_entry=self.root/'native.mjs'
        self.native_log=self.root/'native.jsonl'
        self.native_mode=self.root/'native-mode'
        self.private(self.native_mode,b'complete')
        repository=Path(__file__).resolve().parents[2]
        script='''import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {appendFileSync,readFileSync} from 'node:fs';
globalThis.fetch=async()=>{throw Error('external fetch forbidden');};
const root=ROOT;
const {handleWireRequest}=await import(pathToFileURL(root+'/attendance/moodle/gateway/wire_cli.mjs').href);
const {synthetic}=await import(pathToFileURL(root+'/attendance/moodle/gateway/tests/fixtures/cli/synthetic.mjs').href);
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let input;
for await(const line of lines){input=JSON.parse(line);break;}lines.close();
const mode=readFileSync(MODE,'utf8');
const local=synthetic({blocked:mode==='partial'});
local.object.html='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> <time datetime="2026-10-15T04:00:00Z">15 October 2026</time></div><p>Verbatim synthetic assignment requirements.</p></div>';
if(mode==='unknown')local.object.html='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> Date not announced</div></div>';
local.object.fetched_at=new Date().toISOString();
local.host.exportDir=process.env.MOODLE_GATEWAY_EXPORT_DIR;
const response=await handleWireRequest(input,local.host);
appendFileSync(LOG,JSON.stringify({request:input,response,native_entry:root+'/attendance/moodle/gateway/wire_cli.mjs',native_assignment:root+'/attendance/moodle/gateway/assignment.mjs',native_content:root+'/attendance/moodle/gateway/content.mjs',calls:local.calls})+'\\n',{mode:0o600});
process.stdout.write(JSON.stringify(response)+'\\n');
'''
        self.private(self.native_entry,script.replace('ROOT',json.dumps(str(repository))).replace('MODE',json.dumps(str(self.native_mode))).replace('LOG',json.dumps(str(self.native_log))).encode())
        self.environ['NODE_OPTIONS']=os.environ.get('NODE_OPTIONS','')
        self.environ['PATH']=os.environ['PATH']
        self.save_config()
    def native_records(self):
        return [json.loads(line) for line in self.native_log.read_text().splitlines()] if self.native_log.exists() else []
    def __enter__(self):
        from adapters.secretary_school import core_runtime,broker
        self.stack.enter_context(patch.dict(os.environ,self.environ,clear=True))
        self.stack.enter_context(patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)))
        self.stack.enter_context(patch.object(broker,'peer_uid',return_value=os.geteuid()+10000))
        self.stack.enter_context(native_runtime_boundary(self.native_entry))
        try:
            self.core,self.broker=core_runtime.build_runtime(json.loads(self.config_path.read_text()),provider_env={},trusted_invocation_setup=__import__('core.tests.authority_fixture',fromlist=['setup_school_runtime']).setup_school_runtime)
            self.public=client_for(self.core)
            self.environ['ASSISTHUB_MCP_BINDING_REF']=self.public.binding_ref
            os.environ['ASSISTHUB_MCP_BINDING_REF']=self.public.binding_ref
            self.core.start();self.broker.start()
        except BaseException:
            self.close();raise
        return self
    def __exit__(self,*args):self.close()
    def close(self):
        if self.process is not None:
            if self.process.poll() is None:self.process.terminate()
            out,err=self.process.communicate(timeout=10)
            code=self.process.returncode;self.process=None
            if code!=0:raise AssertionError(('runtime entry exit',code,out,err))
        if self.broker is not None:self.broker.stop();self.broker=None
        if self.core is not None:
            if self.core._thread is not None:self.core.stop()
            else:
                from adapters.secretary_school.core_runtime import close_unstarted_core
                close_unstarted_core(self.core)
            self.core=None
        self.stack.close()
    def start_entry(self):
        # Actual U main parses --config, loads files, builds/starts both servers,
        # waits for SIGTERM and performs its own normal shutdown.
        script='''import os,sys
from types import SimpleNamespace
from unittest.mock import patch
from adapters.secretary_school import core_runtime,broker
from core.tests.test_student_admin_wiring import native_runtime_boundary
from core.tests.authority_fixture import setup_runtime_with_receipt
with patch.object(core_runtime.pwd,"getpwnam",return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), patch.object(broker,"peer_uid",return_value=os.geteuid()+10000), native_runtime_boundary(sys.argv[2] or None):
    sys.exit(core_runtime.main(["--config",sys.argv[1]],trusted_invocation_setup=setup_runtime_with_receipt))
'''
        self.environ['TEST_INVOCATION_RECEIPT']=str(self.root/'invocation-ref')
        self.process=subprocess.Popen([sys.executable,'-c',script,str(self.config_path),str(self.native_entry or '')],env=self.environ,
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        until=time.monotonic()+10
        while time.monotonic()<until:
            if self.process.poll() is not None:
                out,err=self.process.communicate();raise AssertionError(('runtime startup',self.process.returncode,out,err))
            if Path(self.config['broker_socket']).exists():
                self.public.binding_ref=(self.root/'invocation-ref').read_text()
                self.environ['ASSISTHUB_MCP_BINDING_REF']=self.public.binding_ref
                self.public.tool('get_context');return
            time.sleep(.02)
        raise AssertionError('actual_runtime_startup_timeout')
    def count(self, table):
        with sqlite3.connect(self.config['core']['db']) as conn:
            return conn.execute('SELECT count(*) FROM '+table).fetchone()[0]
    def rows(self, sql, args=()):
        with sqlite3.connect(self.config['core']['db']) as conn:
            conn.row_factory=sqlite3.Row
            return [dict(row) for row in conn.execute(sql,args)]
    def signed(self, tool, args, text, event_id):
        event=dict(sender='owner',chat='chat',profile='secretary-school',event_id=event_id,text=text)
        return self.signer.issue(event,tool,args)
    def signed_create(self, selector='admin', event_id='composition-create', text=None):
        args=dict(admin_selector=selector,kind='admin',subject='Visa application')
        command='/student case create '+selector+' '+json.dumps(dict(kind='admin',subject='Visa application'))
        return args,self.signed('create_admin_case',args,text or command,event_id)
    def wire(self,tool,args,credential):
        # Raw wire evidence is deliberately distinct from BrokerClient success.
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(5);connection.connect(self.config['broker_socket'])
            connection.sendall(json.dumps(dict(tool=tool,arguments=args,credential=credential)).encode()+b'\n')
            with connection.makefile('rb') as incoming:return json.loads(incoming.readline())
    def create_wire(self,**kw):
        args,credential=self.signed_create(**kw)
        return self.wire('create_admin_case',args,credential)
    def view(self,case_id):return self.host.service('student_admin','read_admin_case',dict(case_id=case_id),scope='admin')


class CompositionGoogle:
    """Real GoogleApi HTTP/auth, loopback-only mailbox/message/history fixture."""
    def __init__(self,msg,account=ACCOUNT):
        self.msg,self.account,self.calls=msg,account,[]
        fixture=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def answer(self,code,data):
                body=json.dumps(data).encode();self.send_response(code)
                self.send_header('Content-Length',str(len(body)));self.send_header('Content-Type','application/json')
                self.end_headers();self.wfile.write(body)
            def do_POST(self):
                values=parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
                if self.path!='/token' or values.get('refresh_token')!=['synthetic-refresh']:return self.answer(403,{})
                fixture.calls.append(('POST','/token'));self.answer(200,dict(access_token='synthetic-access',expires_in=3600))
            def do_GET(self):
                path=urlsplit(self.path).path
                if self.headers.get('Authorization')!='Bearer synthetic-access':return self.answer(401,{})
                fixture.calls.append(('GET',path))
                if path.endswith('/profile'):return self.answer(200,dict(emailAddress=fixture.account,historyId='h1'))
                if path.endswith('/history'):return self.answer(200,dict(history=[],historyId='h2'))
                if path.endswith('/messages'):return self.answer(200,dict(messages=[dict(id=fixture.msg['id'],threadId='t')]))
                if '/messages/' in path:return self.answer(200,fixture.msg)
                if '/threads/' in path:return self.answer(200,dict(id='t',messages=[fixture.msg]))
                self.answer(404,{})
        self.http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.base='http://127.0.0.1:%d'%self.http.server_port
        self.credentials=dict(client_id='synthetic-client',client_secret='synthetic-secret',refresh_token='synthetic-refresh',token_uri=self.base+'/token')
    def close(self):self.http.shutdown();self.http.server_close();self.thread.join(timeout=5)


def composition_mail_cli(runtime, google, model, *, config=None, selector='admin', seed=True):
    runtime.private(runtime.root/'google.json',json.dumps(google.credentials).encode())
    env=dict(runtime.environ,ASSISTHUB_GOOGLE_CREDENTIALS=str(runtime.root/'google.json'))
    if seed:
        state=watch.State(env['ASSISTHUB_MAIL_STATE']);state.bind_account(ACCOUNT);state.history_id='h1';state.save()
    output=io.StringIO()
    with patch.dict(os.environ,env,clear=True),patch.object(gmail,'API',google.base+'/gmail/v1/users/me'), \
         patch.object(watch,'DeepSeek',return_value=model) as model_factory,contextlib.redirect_stdout(output):
        code=watch.main(['--once','--semantic-mail','--student-runtime-config',str(config or runtime.config_path),
                         '--admin-selector',selector,'--backfill-days','1'])
        runtime.last_model_constructions=model_factory.call_count
    return code,[json.loads(line) for line in output.getvalue().splitlines()]


class StudentEntryCompositionTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='d18-c-',dir='/tmp');self.addCleanup(temp.cleanup)
        self.runtime=CompositionRuntime(Path(temp.name)/'r');self.addCleanup(self.runtime.close)
    def cli(self, google, model, **kwargs):
        return composition_mail_cli(self.runtime,google,model,**kwargs)
    def google_model(self,case_id,account=ACCOUNT):
        text='Visa application has been granted.'
        msg=message(text,'composition-mail');msg['payload']['headers'][1]['value']='Visa application'
        google=CompositionGoogle(msg,account);self.addCleanup(google.close)
        model=AdminModel(dict(case_id=case_id,phase='decided',outcome='granted'),dict(phase=text,outcome=text),'decision')
        return google,model
    def test_actual_main_same_json_broker_wire_then_authenticated_cli_one_final_receipt(self):
        runtime=self.runtime;runtime.start_entry()
        created=runtime.create_wire();self.assertTrue(created['applied'],created)
        case_id=created['case']['case_id']
        # Exact signed intent negatives pass through the actual broker.
        args,cred=runtime.signed_create(event_id='tamper')
        cred=copy.deepcopy(cred);cred['claims']['event']['event_id']='forged'
        self.assertEqual(runtime.wire('create_admin_case',args,cred)['status'],'failed')
        for selector,text in (('missing',None),('admin','quoted create command')):
            refused=runtime.create_wire(selector=selector,text=text,event_id='deny-'+selector)
            self.assertFalse(refused.get('applied',False),refused)
        self.assertEqual(runtime.count('cases'),1)
        google,model=self.google_model(case_id)
        code,logs=self.cli(google,model)
        self.assertEqual(code,0,logs)
        self.assertEqual((logs[0]['backfill']['read'],logs[0]['backfill']['items'],logs[0]['backfill']['core_failed']),(1,1,0),logs)
        view=runtime.view(case_id)
        self.assertEqual((view['phase'],view['case']['outcome']),('decided','granted'))
        self.assertEqual([runtime.count(t) for t in ('source_events','receipts','usage_ledger')],[1,1,1])
        self.assertEqual(len(model.calls),1)
        row=runtime.rows('SELECT * FROM source_events')[0];payload=json.loads(row['payload_json'])
        self.assertEqual(payload['admin_observation'],dict(case_id=case_id,phase='decided',outcome='granted'))
        self.assertEqual(watch.State(runtime.environ['ASSISTHUB_MAIL_STATE']).account_ref,ACCOUNT)
        self.assertIn(('POST','/token'),google.calls)
        for part in ('/profile','/messages/','/threads/','/history'):
            self.assertTrue(any(part in path for method,path in google.calls if method=='GET'),part)
        # Source mailbox binding, stale CAS and late refusal all use real host
        # dispatch. Existing final receipt is not a new semantic envelope.
        receipt=runtime.rows('SELECT receipt_id FROM receipts')[0]['receipt_id']
        args=dict(case_id=case_id,expected_case_version=view['case']['version']-1,
                  expected_phase_version=view['phase_context']['version'],receipt_id=receipt,outcome='granted')
        before=[runtime.count(t) for t in ('cases','case_events','context_items','context_events','tasks','task_events')]
        stale=runtime.host.service('student_admin','decide_admin_case',args,scope='admin')
        self.assertFalse(stale['applied'],stale)
        self.assertEqual([runtime.count(t) for t in ('cases','case_events','context_items','context_events','tasks','task_events')],before)
    def test_actual_cli_refuses_bad_config_grant_selector_before_credentials(self):
        runtime=self.runtime
        for which in ('bad-json','malformed','no-grant','wrong-selector'):
            cfg=copy.deepcopy(runtime.config)
            if which=='malformed':cfg['student_pack']['unknown']=True
            if which=='no-grant':cfg['student_pack']['admin_grants']['admin']['operations'].remove('read_admin_case')
            runtime.private(runtime.root/'invalid.json',b'{malformed' if which=='bad-json' else json.dumps(cfg).encode())
            with self.subTest(which=which),patch.dict(os.environ,runtime.environ,clear=True), \
                 patch.object(watch,'_credentials',side_effect=AssertionError('credentials touched')) as credentials, \
                 patch.object(watch,'DeepSeek',side_effect=AssertionError('model touched')),contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(watch.main(['--once','--semantic-mail','--student-runtime-config',str(runtime.root/'invalid.json'),
                                            '--admin-selector','missing' if which=='wrong-selector' else 'admin']),2)
                credentials.assert_not_called()
            self.assertFalse(Path(runtime.config['core']['db']).exists())
    def test_actual_cli_authenticated_wrong_profile_mailbox_before_model_or_writes(self):
        runtime=self.runtime;runtime.start_entry();case_id=runtime.create_wire()['case']['case_id']
        google,model=self.google_model(case_id,'other@example.invalid')
        counts=[runtime.count(t) for t in ('source_events','receipts','case_events','context_events','usage_ledger')]
        code,logs=self.cli(google,model,seed=False)
        self.assertEqual((code,logs[0]['error']),(2,'student_runtime_mailbox_unverified'))
        self.assertFalse(model.calls)
        self.assertEqual(runtime.last_model_constructions,0)
        self.assertEqual([runtime.count(t) for t in ('source_events','receipts','case_events','context_events','usage_ledger')],counts)
        self.assertFalse(Path(runtime.environ['ASSISTHUB_MAIL_STATE']).exists())
        self.assertTrue(any(path.endswith('/profile') for method,path in google.calls))
    def test_actual_main_invalid_mail_config_before_provider_and_no_database(self):
        from adapters.secretary_school import core_runtime
        runtime=self.runtime
        for which in ('bad-json','malformed-mail','aliased-socket'):
            runtime.save_config()
            runtime.private(runtime.root/'mail.json',json.dumps(runtime.mail_bindings).encode())
            if which=='bad-json':runtime.private(runtime.config_path,b'{malformed')
            if which=='malformed-mail':runtime.private(runtime.root/'mail.json',b'{malformed')
            if which=='aliased-socket':
                cfg=copy.deepcopy(runtime.config);cfg['core']['host_socket']=cfg['core']['socket']
                runtime.private(runtime.config_path,json.dumps(cfg).encode())
            with self.subTest(which=which),patch.dict(os.environ,runtime.environ,clear=True),patch.object(core_runtime,'_env') as provider, \
                 patch.object(core_runtime,'load_key') as key,contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(core_runtime.main(['--config',str(runtime.config_path)]),78)
                provider.assert_not_called();key.assert_not_called()
            self.assertFalse(Path(runtime.config['core']['db']).exists())
    def test_actual_main_invalid_student_config_precedes_provider_credentials(self):
        from adapters.secretary_school import core_runtime
        runtime=self.runtime;runtime.pack['unknown']=True;runtime.save_config()
        with patch.dict(os.environ,runtime.environ,clear=True),patch.object(core_runtime,'_env',wraps=core_runtime._env) as provider, \
             patch.object(core_runtime,'load_key') as key,contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(core_runtime.main(['--config',str(runtime.config_path)]),78)
            key.assert_not_called()
            self.assertFalse(Path(runtime.config['core']['db']).exists())
            provider.assert_not_called()
    def test_actual_broker_client_signed_create_returns_consumable_receipt(self):
        from adapters.secretary_school.broker import BrokerClient
        with self.runtime as runtime:
            args,credential=runtime.signed_create()
            try:
                result=BrokerClient(runtime.config['broker_socket'],timeout=5).call_sync('create_admin_case',args,credential)
            except ValueError:
                # Show whether the failed consumer already caused a real write.
                self.assertEqual(runtime.count('cases'),1)
                raise
            self.assertTrue(result['applied'],result)
            self.assertEqual(runtime.count('cases'),1)

    def test_actual_runtime_cli_sources_binding_cas_and_late_transaction_rollback(self):
        with self.runtime as runtime:
            case_id=runtime.create_wire()['case']['case_id']
            def produce(mid,counterparty):
                text='Visa application needs more documents. Please provide a passport scan to the '+counterparty+'.'
                msg=message(text,mid);msg['payload']['headers'][1]['value']='Visa application'
                google=CompositionGoogle(msg);self.addCleanup(google.close)
                fact=dict(case_id=case_id,phase='needs_more',supplement_title='passport scan',counterparty=counterparty)
                model=AdminModel(fact,dict(phase=text,supplement_title='passport scan',counterparty=counterparty),'needs_more')
                code,logs=self.cli(google,model)
                self.assertEqual(code,0,logs);self.assertEqual(len(model.calls),1)
                return logs
            self.assertEqual(produce('supplement-first','visa office')[0]['backfill']['read'],1)
            view=runtime.view(case_id)
            steps={step['object_kind']:step['item'] for step in view['steps']}
            # The second actual CLI creates one final evidence envelope, but its
            # conservative producer cannot map the changed counterparty.
            second=produce('supplement-second','registrar')[0]['backfill']
            self.assertEqual(second['review'][0]['reason'],'admin_supplement_mapping_unresolved',second)
            row=runtime.rows('SELECT * FROM source_events ORDER BY id DESC LIMIT 1')[0]
            receipt=runtime.rows('SELECT receipt_id FROM receipts WHERE event_id=?',(row['id'],))[0]['receipt_id']
            args=dict(case_id=case_id,expected_case_version=view['case']['version'],expected_phase_version=view['phase_context']['version'],
                receipt_id=receipt,task_id=steps['task']['task_id'],expected_task_version=steps['task']['version'],
                waiting_id=steps['waiting']['waiting_id'],expected_waiting_version=steps['waiting']['version'])
            tables=('cases','case_events','context_items','context_events','case_relations','tasks','task_events','waiting','waiting_events','receipts')
            before=[runtime.count(t) for t in tables]
            stale=runtime.host.service('student_admin','request_admin_supplement',dict(args,expected_phase_version=0),scope='admin')
            self.assertEqual(stale['reason'],'version_conflict',stale)
            # Exact current CAS reaches the real late counterparty refusal after
            # phase/task/link work; Store rolls all those tentative writes back.
            refused=runtime.host.service('student_admin','request_admin_supplement',args,scope='admin')
            self.assertEqual(refused['reason'],'admin_counterparty_mismatch',refused)
            self.assertEqual([runtime.count(t) for t in tables],before)
            self.assertEqual(runtime.view(case_id),view)
            self.assertFalse(runtime.core.store.conn.in_transaction)
            payload=json.loads(row['payload_json'])
            foreign='account:'+hashlib.sha256(b'other@example.invalid').hexdigest()+':semantic:foreign'
            receipt=runtime.public.ingest(c.make_envelope('gmail',foreign,'email_semantic',payload,NOW.isoformat()))
            self.assertEqual(receipt['status'],'accepted',receipt)
            refused=runtime.host.service('student_admin','request_admin_supplement',dict(args,receipt_id=receipt['receipt_id']),scope='admin')
            self.assertEqual(refused['reason'],'admin_source_authority_unavailable',refused)
            self.assertEqual([runtime.count(t) for t in tables[:-1]],before[:-1])
            self.assertEqual(runtime.view(case_id),view)
