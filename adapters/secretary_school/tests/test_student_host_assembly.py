"""D18 adapter assembly; synthetic positives and actual unwired socket negatives."""
import asyncio
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from assisthub_core import contracts as c
from assisthub_core.server import CoreServer
from assisthub_core.store import Store
from adapters.secretary_school.identity import SchoolObjectRef
from adapters.secretary_school.provider import SchoolObservation, SchoolRead
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier

NOW = '2026-10-08T04:00:00Z'


def configuration(root, version=1):
    ref=SchoolObjectRef('site','account','term',1,'assign',2,'B').to_dict()
    return {'checkpoint_dir':str(root/'checkpoints'),
        'school_grants':{'school':{'owner_ref':'legacy','scope':'shared',
            'operations':['submit_student_deadline'],'site_ref':'site','account_ref':'account'}},
        'admin_grants':{'admin':{'owner_ref':'legacy','scope':'shared',
            'operations':['read_admin_case','create_admin_case','decide_admin_case'], 'mail_account_ref':'person@example.test'}},
        'deadline_bindings':[{'school_selector':'school','school_ref':ref,'task_id':'task',
            'deadline_authority':'lms','authority_task_version':version}]}


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='U2-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.config=configuration(self.root)
        self.store=Store(self.root/'core.db',self.root/'blobs');self.addCleanup(self.store.close)
        self.task=self.store.command('record_task',{'title':'actual','due':'2026-10-10','request_key':'original'})['task']
        self.config['deadline_bindings'][0]['task_id']=self.task['task_id']
        self.client=Mock();self.client.ingest.side_effect=self.store.ingest
        self.client.service.return_value={'applied':False,'reason':'synthetic_counterpart_not_applied'}
        self.verifier=TurnVerifier(b'x'*32,owner='owner',chat='chat')
        self.signer=TurnSigner(b'x'*32,owner='owner',chat='chat')
        ref=SchoolObjectRef.from_dict(self.config['deadline_bindings'][0]['school_ref'])
        self.observation=SchoolObservation(ref,'assignment',ref.to_moodle_ref(),'r1',
            {'due_at':'2026-10-12','deadline_role':'lms','deadline_audience':'cohort'})
        self.provider=Mock();self.provider.read_deadlines.return_value=SchoolRead('ok',(self.observation,))

    def assembly(self, config=None, client=None):
        from adapters.secretary_school.service import StudentHostAssembly
        return StudentHostAssembly(self.store,config or self.config,host_socket=str(self.root/'host.sock'),
            verifier=self.verifier,moodle_port=Mock(),client=client or self.client,
            provider_factory=lambda *a,**k:self.provider)

    def event(self, name, args, text, event_id='upstream-1'):
        event={'sender':'owner','chat':'chat','profile':'secretary-school','event_id':event_id,'text':text}
        return event,self.signer.issue(event,name,args)

    def test_config_absent_invalid_fields_ops_identity_and_version(self):
        from adapters.secretary_school.core_runtime import validate_student_pack
        self.assertIsNone(validate_student_pack(None))
        gateway={'site_ref':'site','account_ref':'account'}
        self.assertEqual(validate_student_pack(self.config,moodle_gateway=gateway),self.config)
        for change in ('unknown','op','identity','version','duplicate'):
            bad=copy.deepcopy(self.config)
            if change=='unknown':bad['auto_grant']=True
            if change=='op':bad['school_grants']['school']['operations']=['apply']
            if change=='identity':bad['school_grants']['school']['account_ref']='other'
            if change=='version':bad['deadline_bindings'][0]['authority_task_version']=True
            if change=='duplicate':bad['deadline_bindings']*=2
            with self.subTest(change=change),self.assertRaises(ValueError):
                validate_student_pack(bad,moodle_gateway=gateway)

    def test_missing_config_signed_entry_is_unconfigured_no_default_grant(self):
        from adapters.secretary_school.runtime import SchoolBroker
        broker=SchoolBroker(self.store,self.verifier,provider_env={},spool_dir=self.root/'usage')
        args={'school_selector':'school','task_id':self.task['task_id']}
        event,credential=self.event('submit_student_deadline',args,f"/student deadline school {self.task['task_id']}")
        result=asyncio.run(broker.call('submit_student_deadline',args,credential))
        self.assertEqual(result['reason'],'student_pack_unconfigured')

    def test_signed_intent_mismatch_foreign_and_replay_do_not_call_transport(self):
        from adapters.secretary_school.runtime import SchoolBroker
        assembly=self.assembly();broker=SchoolBroker(self.store,self.verifier,provider_env={},spool_dir=self.root/'usage',student=assembly)
        args={'admin_selector':'admin','kind':'exchange','subject':'application'}
        _,credential=self.event('create_admin_case',args,'/student case create admin '+json.dumps({'kind':'exchange','subject':'other'}))
        self.assertEqual(asyncio.run(broker.call('create_admin_case',args,credential))['status'],'failed')
        self.client.service.assert_not_called()
        text='/student case create admin '+json.dumps({'kind':'exchange','subject':'application'})
        _,credential=self.event('create_admin_case',args,text)
        asyncio.run(broker.call('create_admin_case',args,credential))
        self.assertEqual(asyncio.run(broker.call('create_admin_case',args,credential))['status'],'failed')
        self.client.service.assert_called_once()
        wire=self.client.service.call_args.args
        self.assertEqual(wire[:2],('student_admin','create_admin_case'))
        self.assertEqual(set(wire[2]),{'kind','subject','credential'})

    def test_deadline_wire_exact_original_persisted_retry_survives_restart(self):
        assembly=self.assembly();args={'school_selector':'school','task_id':self.task['task_id']}
        event,credential=self.event('submit_student_deadline',args,f"/student deadline school {self.task['task_id']}")
        assembly.call('submit_student_deadline',args,credential,event)
        proposal=copy.deepcopy(self.client.service.call_args.args[2])
        self.assertEqual(set(proposal),{'request_key','proposal_hash','observation_refs','expected_versions','effects'})
        self.assertEqual(proposal['effects'][0]['type'],'reschedule_task')
        c.validate_interpretation_proposal(proposal)
        self.store.command('reschedule_task',{'task_id':self.task['task_id'],'due':'2026-10-20'})
        self.provider.read_deadlines.side_effect=AssertionError('saved retry must not rebuild')
        self.assembly().call('submit_student_deadline',args,credential,event)
        self.assertEqual(self.client.service.call_args.args[2],proposal)
        self.assertTrue(list((self.root/'checkpoints').glob('*.json')))
        self.assertFalse(self.store.conn.in_transaction)

    def test_stale_mapping_unknown_authority_partial_and_manual_never_submit(self):
        args={'school_selector':'school','task_id':self.task['task_id']}
        event,credential=self.event('submit_student_deadline',args,f"/student deadline school {self.task['task_id']}")
        for change in ('version','unknown','term','cohort','partial','source'):
            config=copy.deepcopy(self.config)
            if change=='version':config['deadline_bindings'][0]['authority_task_version']=2
            if change=='unknown':config['deadline_bindings'][0]['deadline_authority']='unknown'
            if change in ('term','cohort'):config['deadline_bindings'][0]['school_ref'][change+'_ref']=None
            self.provider.read_deadlines.return_value=SchoolRead('partial',(self.observation,),('semantic_missing',)) if change=='partial' else SchoolRead('ok',(self.observation,))
            if change=='source':
                self.provider.read_deadlines.return_value=SchoolRead('ok',(SchoolObservation(self.observation.ref,'assignment',self.observation.ref.to_moodle_ref(),'r1',{'due_at':'2026-10-12','deadline_role':'manual','deadline_audience':'cohort'}),))
            with self.subTest(change=change):
                result=self.assembly(config).call('submit_student_deadline',args,credential,event)
                self.assertFalse(result['applied'])
                self.client.service.assert_not_called()

    def test_actual_socket_absent_services_fail_closed_without_registration(self):
        from adapters.secretary_school.core_port import StudentDeadlineCorePort, StudentAdminCorePort
        server=CoreServer(self.root/'socket.db',self.root/'socket-blobs',self.root/'worker.sock',host_socket_path=self.root/'h.sock')
        server.start();self.addCleanup(server.stop)
        assembly=self.assembly();args={'school_selector':'school','task_id':self.task['task_id']}
        event,credential=self.event('submit_student_deadline',args,f"/student deadline school {self.task['task_id']}")
        assembly.call('submit_student_deadline',args,credential,event)
        proposal=self.client.service.call_args.args[2]
        deadline=StudentDeadlineCorePort(str(self.root/'h.sock'),'school',self.config['school_grants']['school'])
        admin=StudentAdminCorePort(str(self.root/'h.sock'),'admin',self.config['admin_grants']['admin'])
        self.assertEqual(deadline.submit(proposal)['reason'],'student_interpretation_unconfigured')
        self.assertEqual(admin.read_admin_case('case')['reason'],'student_admin_unconfigured')
        admin.client=Mock()
        with self.assertRaises(ValueError):admin.command('decide_admin_case',{'owner_ref':'forged'})
        admin.client.service.assert_not_called()

    def test_complete_admin_source_required_fixture_not_runtime_producer(self):
        assembly=self.assembly()
        self.client.service.return_value={'case':{'case_id':'case','version':1,'owner_ref':'legacy','scope':'shared','lifecycle':'open'},'phase_context':None,'phase':None}
        payload={'admin_observation':{'case_id':'case','phase':'decided','outcome':'granted'}}
        source_id='account:'+__import__('hashlib').sha256(b'person@example.test').hexdigest()+':semantic:message'
        receipt=self.store.ingest(c.make_envelope('gmail',source_id,'email_semantic',payload,NOW))
        args={'admin_selector':'admin','case_id':'case','expected_case_version':1,'expected_phase_version':0,'receipt_id':receipt['receipt_id'],'outcome':'granted'}
        text='/student admin decide_admin_case admin '+json.dumps({k:v for k,v in args.items() if k!='admin_selector'})
        event,credential=self.event('decide_admin_case',args,text)
        result=assembly.call('decide_admin_case',args,credential,event)
        self.assertFalse(result['applied'])
        self.assertEqual(result['reason'],'admin_evidence_unresolved')
        self.client.service.assert_not_called()

    def test_operator_version_pin_rechecked_after_remote_read(self):
        assembly=self.assembly();args={'school_selector':'school','task_id':self.task['task_id']}
        event,credential=self.event('submit_student_deadline',args,f"/student deadline school {self.task['task_id']}")
        def remote(*args):
            self.assertFalse(self.store.conn.in_transaction)
            self.store.command('reschedule_task',{'task_id':self.task['task_id'],'due':'2026-10-20'})
            return SchoolRead('ok',(self.observation,))
        self.provider.read_deadlines.side_effect=remote
        result=assembly.call('submit_student_deadline',args,credential,event)
        self.assertEqual(result['reason'],'student_deadline_authority_stale')
        self.client.service.assert_not_called()
        self.assertEqual(assembly.config['deadline_bindings'][0]['authority_task_version'],1)

    def test_independent_empty_and_wrong_scope_grants_never_submit(self):
        args={'school_selector':'school','task_id':self.task['task_id']}
        event,credential=self.event('submit_student_deadline',args,f"/student deadline school {self.task['task_id']}")
        for patch in ({'operations':[]},{'owner_ref':'other','scope':'private'}):
            config=copy.deepcopy(self.config);config['school_grants']['school'].update(patch)
            result=self.assembly(config).call('submit_student_deadline',args,credential,event)
            self.assertFalse(result['applied']);self.client.service.assert_not_called()
        config=copy.deepcopy(self.config);config['admin_grants']['admin']['operations']=[]
        args={'admin_selector':'admin','kind':'exchange','subject':'application'}
        event,credential=self.event('create_admin_case',args,'/student case create admin '+json.dumps({'kind':'exchange','subject':'application'}))
        self.assertEqual(self.assembly(config).call('create_admin_case',args,credential,event)['reason'],'student_grant_denied')
        self.client.service.assert_not_called()

    def test_original_create_intent_and_key_stable_new_credential_no_secret_checkpoint(self):
        args={'admin_selector':'admin','kind':'exchange','subject':'application'}
        text='/student case create admin '+json.dumps({'kind':'exchange','subject':'application'})
        assembly=self.assembly();event,credential=self.event('create_admin_case',args,text)
        assembly.call('create_admin_case',args,credential,event)
        first=[p.read_text() for p in (self.root/'checkpoints').glob('*.json')]
        event,second=self.event('create_admin_case',args,text)
        self.assembly().call('create_admin_case',args,second,event)
        self.assertEqual(first,[p.read_text() for p in (self.root/'checkpoints').glob('*.json')])
        self.assertNotIn('credential',first[0]);self.assertNotIn('mac',first[0]);self.assertIn('student-admin:',first[0])
        changed=dict(args,subject='other');event,credential=self.event('create_admin_case',changed,'/student case create admin '+json.dumps({'kind':'exchange','subject':'other'}))
        calls=self.client.service.call_count
        self.assertEqual(assembly.call('create_admin_case',changed,credential,event)['reason'],'student_original_intent_conflict')
        self.assertEqual(self.client.service.call_count,calls)

    def test_synthetic_complete_admin_receipt_exact_wire_and_wrong_mailbox_refusal(self):
        # Manufactured fixture proves source-readback/adapter forwarding ONLY;
        # no model, authenticated Gmail fetch, or Core admin evaluator is wired.
        payload={'admin_observation':{'case_id':'case','phase':'decided','outcome':'granted'},
            'coverage':dict.fromkeys(('complete','thread_complete','attachments_complete','scope_resolved'),True),
            'body_hash':c.content_hash({'fixture':'body'}),'thread_hash':c.content_hash({'fixture':'thread'})}
        view={'case':{'case_id':'case','version':1,'owner_ref':'legacy','scope':'shared','lifecycle':'open'},'phase_context':None}
        self.client.service.side_effect=lambda domain,op,args,**kw:view if op=='read_admin_case' else {'applied':False,'reason':'synthetic_counterpart'}
        for account in ('other@example.test','person@example.test'):
            source_id='account:'+__import__('hashlib').sha256(account.encode()).hexdigest()+':semantic:message'
            receipt=self.store.ingest(c.make_envelope('gmail',source_id,'email_semantic',payload,NOW))
            args={'admin_selector':'admin','case_id':'case','expected_case_version':1,'expected_phase_version':0,'receipt_id':receipt['receipt_id'],'outcome':'granted'}
            event,credential=self.event('decide_admin_case',args,'/student admin decide_admin_case admin '+json.dumps({k:v for k,v in args.items() if k!='admin_selector'}))
            result=self.assembly().call('decide_admin_case',args,credential,event)
            if account.startswith('other'):
                self.assertEqual(result['reason'],'admin_source_authority_unavailable');self.client.service.assert_not_called()
            else:
                wire=self.client.service.call_args
                self.assertEqual(wire.args[:2],('student_admin','decide_admin_case'))
                self.assertEqual(set(wire.args[2]),set(args)-{'admin_selector'})
                self.assertEqual(wire.kwargs,{'scope':'admin'})

    def test_source_current_confirmation_and_corrupt_checkpoint_refuse(self):
        assembly=self.assembly();args={'school_selector':'school','task_id':self.task['task_id']}
        event,credential=self.event('submit_student_deadline',args,f"/student deadline school {self.task['task_id']}")
        assembly.call('submit_student_deadline',args,credential,event)
        checkpoint=next((self.root/'checkpoints').glob('*.json'));checkpoint.write_text('{broken')
        calls=self.client.service.call_count
        self.assertFalse(self.assembly().call('submit_student_deadline',args,credential,event)['applied'])
        self.assertEqual(self.client.service.call_count,calls)
        source=c.make_envelope('moodle','object','school_observation',{'value':1},NOW)
        old=self.store.ingest(source)
        self.store.ingest(c.make_envelope('moodle','object','school_observation',{'value':2},'2026-10-08T04:01:00Z'))
        reader=assembly._reader()
        try:
            with self.assertRaisesRegex(ValueError,'student_source_stale'):
                assembly._source(reader,old['receipt_id'])
        finally:reader.close()

    def test_invalid_student_config_fails_before_core_credentials_or_allocation(self):
        from unittest.mock import patch
        from adapters.secretary_school import core_runtime
        with patch('assisthub_core.server.CoreServer') as server,patch.object(core_runtime,'load_key') as key:
            with self.assertRaises(ValueError):core_runtime.build_runtime({'student_pack':{'unknown':True}},provider_env={})
        server.assert_not_called();key.assert_not_called()

    def test_optional_runtime_composes_existing_broker_and_future_constructor_pass_through(self):
        # Synthetic constructor ONLY: the actual base route absence is exercised
        # separately over a real CoreServer socket above. No activation occurs.
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from adapters.secretary_school import core_runtime
        core=SimpleNamespace(store=self.store,services=SimpleNamespace(release=Mock()),
            moodle_gateway_owner_ref='owner',tool_scope='shared',
            moodle_gateway=SimpleNamespace(host={'site_ref':'site','account_ref':'account'}))
        config={'source_root':str(Path(core_runtime.__file__).resolve().parents[2]),'school_user':'fixture',
            'core_turn_key_file':'fixture','owner':'owner','chat':'chat','student_pack':self.config,
            'moodle_gateway':{'site_ref':'site','account_ref':'account'},
            'release':{'root':'/tmp/fixture','targets':{},'hermes_python':'fixture','hermes_source':'fixture',
                       'tools':[],'scenario_command':['fixture']},
            'core':{'db':'fixture','blobs':'fixture','socket':'worker','host_socket':'host'},
            'broker_socket':'broker','usage_spool':'usage'}
        calls=[]
        def future_core(db, blobs, socket, *, student_pack=None, student_turn_verifier=None, **kwargs):
            calls.append((student_pack,student_turn_verifier));return core
        with patch('assisthub_core.server.CoreServer',future_core), \
             patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), \
             patch.object(core_runtime,'load_key',return_value=b'x'*32), \
             patch.object(core_runtime,'HermesDiscovery'),patch.object(core_runtime,'TrustedScenarioCommand'), \
             patch.object(core_runtime,'release_factory'),patch('adapters.moodle_gateway.runtime.runtime_factory'), \
             patch('assisthub_core.skills_release.runtime.refresh_visibility'),patch.object(core_runtime,'BrokerServer') as ipc:
            result=core_runtime.build_runtime(config,provider_env={})
        broker=ipc.call_args.args[1]
        self.assertIs(result[0],core);self.assertIs(broker.store,self.store)
        self.assertIsNotNone(broker.student);self.assertEqual(calls[0][0],self.config)
        self.assertIsNot(calls[0][1],broker.verifier)
        self.assertTrue(callable(calls[0][1].verify_create_intent))
        self.assertFalse(hasattr(calls[0][1],'verify'))
        self.assertIs(broker.student.verifier,broker.verifier)
        args={'admin_selector':'admin','kind':'exchange','subject':'application'}
        event={'sender':'owner','chat':'chat','profile':'secretary-school','event_id':'constructor-smoke',
            'text':'/student case create admin '+json.dumps({'kind':'exchange','subject':'application'})}
        credential=TurnSigner(b'x'*32,owner='owner',chat='chat').issue(event,'create_admin_case',args)
        broker.verifier.verify(credential,'create_admin_case',args)
        # Future Core constructor receives ONLY the frozen ducktype keyword API.
        self.assertEqual(calls[0][1].verify_create_intent(credential,**args),event)
        self.assertEqual(broker.student.deadlines['school'].grant,self.config['school_grants']['school'])

    def test_all_six_admin_shapes_and_finite_grants_no_generic_escape(self):
        from adapters.secretary_school.core_port import StudentAdminCorePort
        grant=copy.deepcopy(self.config['admin_grants']['admin'])
        grant['operations']=['read_admin_case','create_admin_case','set_admin_phase','request_admin_supplement','decide_admin_case','close_admin_case']
        port=StudentAdminCorePort('fixture','admin',grant,client=self.client)
        common={'case_id':'case','expected_case_version':1,'expected_phase_version':0,'receipt_id':'receipt'}
        shapes={'read_admin_case':{'case_id':'case'},'create_admin_case':{'kind':'exchange','subject':'application','credential':{}},
            'set_admin_phase':dict(common,phase='acknowledged'),'request_admin_supplement':dict(common,task_id='task',expected_task_version=1),
            'decide_admin_case':dict(common,outcome='granted'),'close_admin_case':common}
        for operation,args in shapes.items():
            port.command(operation,args)
            self.assertEqual(self.client.service.call_args.args,('student_admin',operation,args))
        for operation,args in [('execute',{}),('decide_admin_case',dict(common,outcome='pending')),
                ('set_admin_phase',dict(common,phase='closed')),('close_admin_case',dict(common,expected_case_version=True)),
                ('request_admin_supplement',dict(common,task_id='task')),
                ('read_admin_case',{'case_id':'case','commands':[]})]:
            calls=self.client.service.call_count
            with self.subTest(operation=operation,args=args),self.assertRaises(ValueError):port.command(operation,args)
            self.assertEqual(self.client.service.call_count,calls)




class U3CreateIntentTests(unittest.TestCase):
    """Real existing HMAC verifier/parser, no Core parser/raw-verify fallback."""
    def setUp(self):
        self.key=b'v'*32
        self.args={'admin_selector':'admin','kind':'exchange','subject':'application'}
        self.event={'sender':'owner','chat':'chat','profile':'secretary-school','event_id':'stable-event',
            'text':'/student case create admin '+json.dumps({'kind':'exchange','subject':'application'})}
        self.signer=TurnSigner(self.key,owner='owner',chat='chat',clock=lambda:2000)
        self.auth=TurnVerifier(self.key,owner='owner',chat='chat',clock=lambda:2001)

    def wrapper(self):
        from adapters.secretary_school.core_runtime import StudentCreateIntentVerifier
        return StudentCreateIntentVerifier(self.auth)

    def test_real_verified_event_after_consumed_nonce_and_stable_renewed_credential(self):
        credential=self.signer.issue(self.event,'create_admin_case',self.args)
        self.auth.verify(credential,'create_admin_case',self.args)
        wrapper=self.wrapper()
        self.assertIs(wrapper.verify_create_intent(credential,**self.args),credential['claims']['event'])
        self.assertEqual(wrapper.verify_create_intent(credential,**self.args),self.event)
        with self.assertRaises(ValueError):self.auth.verify(credential,'create_admin_case',self.args)
        renewed=self.signer.issue(self.event,'create_admin_case',self.args)
        self.assertEqual(wrapper.verify_create_intent(renewed,**self.args),self.event)
        self.assertFalse(hasattr(wrapper,'verify'))
        self.assertFalse(hasattr(wrapper,'parse_command'))

    def test_wrong_selector_kind_subject_and_signed_valid_text_mismatch(self):
        credential=self.signer.issue(self.event,'create_admin_case',self.args)
        for field in ('admin_selector','kind','subject'):
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.wrapper().verify_create_intent(credential,**dict(self.args,**{field:'other'}))
        for text in ('create the case please',
                '/student case create other '+json.dumps({'kind':'exchange','subject':'application'}),
                '/student case create admin '+json.dumps({'kind':'other','subject':'application'}),
                '/student case create admin '+json.dumps({'kind':'exchange','subject':'other'})):
            signed=self.signer.issue(dict(self.event,text=text),'create_admin_case',self.args)
            # Valid HMAC and args is insufficient; exact original user intent is required.
            self.auth.verify(signed,'create_admin_case',self.args,consume=False)
            with self.subTest(text=text),self.assertRaises(ValueError):
                self.wrapper().verify_create_intent(signed,**self.args)

    def test_expired_wrong_principal_event_id_and_tampering(self):
        import hashlib,hmac
        from adapters.secretary_school.turn_auth import canonical
        credential=self.signer.issue(self.event,'create_admin_case',self.args)
        expired=TurnSigner(self.key,owner='owner',chat='chat',clock=lambda:1).issue(self.event,'create_admin_case',self.args)
        with self.assertRaises(ValueError):self.wrapper().verify_create_intent(expired,**self.args)
        for patch in ({'sender':'other'},{'chat':'other'},{'profile':'other'},{'event_id':''},{'event_id':7}):
            signed=copy.deepcopy(credential);signed['claims']['event'].update(patch)
            # Re-sign with synthetic fixture key to exercise principal/event validation.
            signed['mac']=hmac.new(self.key,canonical(signed['claims']),hashlib.sha256).hexdigest()
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.wrapper().verify_create_intent(signed,**self.args)
        tampered=copy.deepcopy(credential);tampered['claims']['event']['event_id']='changed-without-mac'
        with self.assertRaises(ValueError):self.wrapper().verify_create_intent(tampered,**self.args)


class U3MailBindingsTests(unittest.TestCase):
    """Actual archived D17 loader + isolated private temp config only."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='U3-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.bindings={'mail-reader':{'owner_ref':'legacy','scope':'shared',
            'account_ref':' PERSON@EXAMPLE.TEST ','read':True,'write':False}}
        self.path=self.root/'mail.json';self.path.write_text(json.dumps(self.bindings));self.path.chmod(0o600)
        from adapters.secretary_school import core_runtime
        self.config={'source_root':str(Path(core_runtime.__file__).resolve().parents[2]),'school_user':'fixture',
            'core_turn_key_file':'synthetic-key','owner':'owner','chat':'chat',
            'release':{'root':str(self.root/'release'),'targets':{},'hermes_python':'fixture','hermes_source':'fixture',
                       'tools':[],'scenario_command':['fixture']},
            'core':{'db':str(self.root/'core.db'),'blobs':str(self.root/'blobs'),
                    'socket':str(self.root/'worker.sock'),'host_socket':str(self.root/'host.sock')},
            'broker_socket':str(self.root/'broker.sock'),'usage_spool':str(self.root/'usage')}

    def load(self, path):
        import os
        from unittest.mock import patch
        from adapters.secretary_school.core_runtime import load_runtime_mail_bindings
        env={} if path is None else {'ASSISTHUB_MAIL_BINDINGS_FILE':str(path)}
        with patch.dict(os.environ,env,clear=True):return load_runtime_mail_bindings(self.config)

    def test_declared_dependency_actual_private_loader_and_absent_behavior(self):
        from assisthub_core import interpretation
        self.assertTrue(Path(interpretation.__file__).resolve().is_relative_to(Path('/tmp/assisthub-state-20261007/D17-runtime/core').resolve()))
        self.assertEqual(self.load(None),{})
        loaded=self.load(self.path)
        self.assertEqual(loaded['mail-reader']['account_ref'],'person@example.test')
        self.assertFalse(loaded['mail-reader']['write'])

    def test_relative_blank_invalid_world_readable_symlink_and_missing_before_key_or_core(self):
        import os
        from unittest.mock import patch
        from adapters.secretary_school import core_runtime
        invalid=self.root/'invalid.json';invalid.write_text('{broken');invalid.chmod(0o600)
        public=self.root/'public.json';public.write_text(json.dumps(self.bindings));public.chmod(0o644)
        link=self.root/'linked.json';link.symlink_to(self.path)
        bad_grant=self.root/'bad-grant.json';bad_grant.write_text(json.dumps({'reader':{'write':True}}));bad_grant.chmod(0o600)
        for path in ('mail.json','', ' ',invalid,public,link,self.root/'missing.json',bad_grant):
            with self.subTest(path=str(path)),patch.dict(os.environ,{'ASSISTHUB_MAIL_BINDINGS_FILE':str(path)},clear=True), \
                 patch.object(core_runtime,'load_key') as key,patch('assisthub_core.server.CoreServer') as server:
                with self.assertRaises((ValueError,OSError)):core_runtime.build_runtime(self.config,provider_env={})
                key.assert_not_called();server.assert_not_called()

    def test_configured_mail_requires_nonempty_distinct_host_socket_before_key_or_core(self):
        import os
        from unittest.mock import patch
        from adapters.secretary_school import core_runtime
        alias=self.root/'worker-alias';alias.symlink_to(self.config['core']['socket'])
        for host in (None,'',' ',self.config['core']['socket'],str(alias)):
            config=copy.deepcopy(self.config);config['core']['host_socket']=host
            with self.subTest(host=host),patch.dict(os.environ,{'ASSISTHUB_MAIL_BINDINGS_FILE':str(self.path)},clear=True), \
                 patch.object(core_runtime,'load_key') as key,patch('assisthub_core.server.CoreServer') as server:
                with self.assertRaises(ValueError):core_runtime.build_runtime(config,provider_env={})
                key.assert_not_called();server.assert_not_called()

    def test_actual_d17_constructor_receives_mail_only_no_student_inference(self):
        import os
        from types import SimpleNamespace
        from unittest.mock import patch
        from adapters.secretary_school import core_runtime
        with patch.dict(os.environ,{'ASSISTHUB_MAIL_BINDINGS_FILE':str(self.path)},clear=True), \
             patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), \
             patch.object(core_runtime,'load_key',return_value=b'x'*32), \
             patch.object(core_runtime,'HermesDiscovery'),patch.object(core_runtime,'TrustedScenarioCommand'), \
             patch.object(core_runtime,'release_factory',return_value=lambda store:SimpleNamespace(store=store)), \
             patch('assisthub_core.skills_release.runtime.refresh_visibility'):
            core,ipc=core_runtime.build_runtime(self.config,provider_env={})
        self.addCleanup(core_runtime.close_unstarted_core,core)
        def close_ipc():
            ipc.server.server_close();ipc.path.unlink(missing_ok=True)
        self.addCleanup(close_ipc)
        self.assertEqual(core.services.mail_interpretation.bindings['mail-reader']['account_ref'],'person@example.test')
        self.assertIsNone(ipc.server.broker.student)
        self.assertIsNone(core._host_thread)
        self.assertIsNone(ipc.thread)

    def test_cli_rejects_invalid_mail_before_provider_credentials(self):
        import os
        from unittest.mock import patch
        from adapters.secretary_school import core_runtime
        provider=self.root/'provider.env';provider.write_text('synthetic fixture');provider.chmod(0o600)
        config=dict(self.config,provider_env_file=str(provider))
        path=self.root/'runtime.json';path.write_text(json.dumps(config));path.chmod(0o600)
        original=Path.read_text;reads=[]
        def track(node,*args,**kwargs):
            reads.append(node);return original(node,*args,**kwargs)
        with patch.dict(os.environ,{'ASSISTHUB_MAIL_BINDINGS_FILE':'relative.json'},clear=True), \
             patch.object(Path,'read_text',track),patch.object(core_runtime,'_env') as env, \
             patch.object(core_runtime,'load_key') as key,patch('assisthub_core.server.CoreServer') as server:
            self.assertEqual(core_runtime.main(['--config',str(path)]),78)
        self.assertIn(path,reads);self.assertNotIn(provider,reads)
        env.assert_not_called();key.assert_not_called();server.assert_not_called()


class U4MainBoundaryTests(unittest.TestCase):
    """Real CLI validation before any synthetic provider-file access."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='U4-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.provider=self.root/'provider.env'
        self.body='# synthetic U4 fixture\n'
        self.provider.write_text(self.body);self.provider.chmod(0o600)
        self.path=self.root/'runtime.json'
        self.config={'provider_env_file':str(self.provider),'student_pack':configuration(self.root),
                     'moodle_gateway':{'site_ref':'site','account_ref':'account'}}

    def run_main(self, config, *, forbid_provider):
        import os
        from unittest.mock import patch
        from adapters.secretary_school import core_runtime
        self.path.write_text(json.dumps(config));self.path.chmod(0o600)
        original_stat=Path.stat;original_read=Path.read_text;access=[];reads=[]
        def stat(node,*args,**kwargs):
            if node==self.provider:
                access.append('stat')
                if forbid_provider:raise AssertionError('provider stat forbidden')
            return original_stat(node,*args,**kwargs)
        def read(node,*args,**kwargs):
            reads.append(node)
            if node==self.provider:
                access.append('read')
                if forbid_provider:raise AssertionError('provider read forbidden')
            return original_read(node,*args,**kwargs)
        def stop_at_provider(body):
            access.append('env')
            raise ValueError('synthetic_stop_at_provider_boundary')
        with patch.dict(os.environ,{},clear=True),patch.object(Path,'stat',stat), \
             patch.object(Path,'read_text',read), \
             patch.object(core_runtime,'_env',side_effect=stop_at_provider) as env:
            self.assertEqual(core_runtime.main(['--config',str(self.path)]),78)
        self.assertIn(self.path,reads)
        if forbid_provider:
            self.assertEqual(access,[])
            env.assert_not_called()
        else:
            env.assert_called_once_with(self.body)
            self.assertLess(access.index('stat'),access.index('read'))
            self.assertEqual(access[-2:],['read','env'])

    def test_invalid_student_pack_precedes_provider_stat_and_read(self):
        self.config['student_pack']={'unexpected':True}
        self.run_main(self.config,forbid_provider=True)

    def test_gateway_binding_mismatch_precedes_provider_stat_and_read(self):
        self.config['moodle_gateway']['account_ref']='other-account'
        self.run_main(self.config,forbid_provider=True)

    def test_valid_and_absent_student_pack_reach_provider_boundary(self):
        for present in (True,False):
            config=copy.deepcopy(self.config)
            if not present:config.pop('student_pack')
            with self.subTest(student_pack_present=present):
                self.run_main(config,forbid_provider=False)


if __name__=='__main__':unittest.main()
