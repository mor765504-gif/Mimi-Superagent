from core.tests.authority_fixture import school_binding
"""D18 adapter assembly; synthetic positives and actual unwired socket negatives."""
import asyncio
import copy
import json
import tempfile
import unittest
import importlib
import os
import subprocess
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from assisthub_core import contracts as c
from assisthub_core.server import CoreServer
from assisthub_core.store import Store
from adapters.secretary_school.identity import SchoolObjectRef
from adapters.secretary_school.provider import SchoolObservation, SchoolRead
from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from adapters.secretary_school.tests.trusted_probe_fixture import system_probe_command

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
        def remote(*args,**kwargs):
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

    def test_native_literal_and_slash_preserve_original_text_and_create_key(self):
        from adapters.secretary_school.core_port import student_create_request_key
        from adapters.secretary_school.school_commands import parse_command
        keys=[]
        for prefix in ('student ','/student '):
            event=dict(self.event,text=prefix+'case create admin '+json.dumps({'kind':'exchange','subject':'application'}))
            self.assertEqual(parse_command(event['text']),('create_admin_case',self.args))
            credential=self.signer.issue(event,'create_admin_case',self.args)
            verified=self.wrapper().verify_create_intent(credential,**self.args)
            self.assertEqual(verified,event)
            self.assertEqual(verified['text'],event['text'])
            keys.append(student_create_request_key('legacy','shared',verified,'exchange','application'))
            renewed=self.signer.issue(event,'create_admin_case',self.args)
            self.assertEqual(self.wrapper().verify_create_intent(renewed,**self.args),event)
        self.assertEqual(keys[0],keys[1])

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
        self.assertTrue(Path(interpretation.__file__).resolve().is_relative_to((Path(__file__).resolve().parents[3]/'core').resolve()))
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


class U6SuccessorNativeTests(unittest.TestCase):
    """Signed default Student consumer, actual native bytes and D18 Unix apply."""
    def setUp(self):
        from adapters.secretary_school.core_port import MoodleCorePort
        from adapters.secretary_school.core_runtime import StudentCreateIntentVerifier
        from adapters.secretary_school.service import StudentHostAssembly
        from adapters.secretary_school.runtime import SchoolBroker
        from adapters.moodle_gateway.node_client import NodeGatewayClient
        from adapters.moodle_gateway.runtime import StorePort
        from adapters.moodle_gateway.service import MoodleGatewayService
        from assisthub_core.core_protocol import CoreClient
        from datetime import datetime, timezone
        archive=(Path(__file__).resolve().parents[3]/'core'/'assisthub_core').resolve()
        repository=Path(__file__).resolve().parents[3]
        origins={}
        for name in ('assisthub_core.store','assisthub_core.server','assisthub_core.service_host',
                     'assisthub_core.interpretation','assisthub_core.core_protocol',
                     'adapters.secretary_school.provider','adapters.secretary_school.service',
                     'adapters.secretary_school.core_port','adapters.moodle_gateway.service',
                     'adapters.moodle_gateway.runtime','adapters.moodle_gateway.node_client'):
            path=Path(importlib.import_module(name).__file__).resolve()
            self.assertTrue(path.is_relative_to(archive if name.startswith('assisthub_core.') else repository),str(path))
            origins[name]=str(path)
        print('U6_SUCCESSOR_ORIGINS '+json.dumps(origins),flush=True)
        self.tmp=tempfile.TemporaryDirectory(prefix='U6-successor-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        staging=self.root/'staging';staging.mkdir(mode=0o700)
        self.ref=SchoolObjectRef('synthetic-site','synthetic-account','T2',41,'course_module',71,'B')
        # Seed and close the sole writer before real CoreServer opens it.
        seed=Store(self.root/'core.db',self.root/'blobs')
        try:self.task=seed.command('record_task',{'title':'Synthetic exact CMID deadline','due':'2026-10-10','request_key':'successor:task'})['task']
        finally:seed.close()
        self.config={'checkpoint_dir':str(self.root/'checkpoints'),
            'school_grants':{'school':{'owner_ref':'legacy','scope':'shared','operations':['submit_student_deadline'],
                'site_ref':self.ref.site_ref,'account_ref':self.ref.account_ref}},'admin_grants':{},
            'deadline_bindings':[dict(school_selector='school',school_ref=self.ref.to_dict(),
                task_id=self.task['task_id'],deadline_authority='lms',authority_task_version=1)]}
        self.signer=TurnSigner(b's'*32,owner='owner',chat='chat')
        self.verifier=TurnVerifier(b's'*32,owner='owner',chat='chat')
        self.native_records=[];self.submissions=[];self.ingests=[]
        self.after_native=None;self.before_submit=None
        entry=self.root/'native.mjs'
        entry.write_text('''
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
globalThis.fetch=async()=>{throw Error('external fetch forbidden');};
const root=ROOT;
const {handleWireRequest}=await import(pathToFileURL(root+'/attendance/moodle/gateway/wire_cli.mjs').href);
const {synthetic}=await import(pathToFileURL(root+'/attendance/moodle/gateway/tests/fixtures/cli/synthetic.mjs').href);
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let input;
for await(const line of lines){input=JSON.parse(line);break;}lines.close();
const local=synthetic({blocked:process.env.SYNTHETIC_MODE==='partial'});
local.object.html='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> <time datetime="2026-10-15T04:00:00Z">15 October 2026</time></div><p>Verbatim synthetic assignment requirements.</p></div>';
if(process.env.SYNTHETIC_MODE==='unknown')local.object.html='<div id="region-main"><div class="activity-dates"><strong>Due:</strong> Date not announced</div></div>';
local.object.fetched_at=new Date().toISOString();
local.host.exportDir=process.env.SYNTHETIC_EXPORT_DIR;
const value=await handleWireRequest(input,local.host);
process.stderr.write(JSON.stringify({native_entry:root+'/attendance/moodle/gateway/wire_cli.mjs',native_assignment:root+'/attendance/moodle/gateway/assignment.mjs',native_content:root+'/attendance/moodle/gateway/content.mjs',calls:local.calls})+'\\n');
process.stdout.write(JSON.stringify(value)+'\\n');
'''.replace('ROOT',json.dumps(str(repository))))

        def runner(argv,**kwargs):
            completed=subprocess.run(argv,**kwargs)
            record=dict(request=json.loads(kwargs['input']),exit_code=completed.returncode,
                        stdout=completed.stdout,stderr=completed.stderr)
            self.native_records.append(record)
            print('U6_SUCCESSOR_NATIVE '+json.dumps(record),flush=True)
            self.assertEqual(completed.returncode,0,completed.stderr)
            for key in ('native_entry','native_assignment','native_content'):
                self.assertTrue(Path(json.loads(completed.stderr)[key]).is_relative_to(repository))
            if self.after_native:self.after_native()
            return completed
        self.node=NodeGatewayClient(['node',str(entry)],runner=runner,env={
            'PATH':os.environ['PATH'],'NODE_OPTIONS':os.environ.get('NODE_OPTIONS',''),
            'SYNTHETIC_EXPORT_DIR':str(staging),'SYNTHETIC_MODE':'complete'})
        host=dict(owner_ref='legacy',scope='shared',account_ref=self.ref.account_ref,site_ref=self.ref.site_ref,
            chat_ref='synthetic-chat',staging_dir=str(staging),spool_dir=str(self.root/'spool'),
            limits={'max_cache_age_s':900,'max_file_bytes':1048576,'max_bundle_bytes':8388608})
        def gateway(store,**kwargs):
            return MoodleGatewayService(self.node,StorePort(store,host,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(staging)}),
                host_ctx=host,publisher=None,packager=None,clock=lambda:datetime.now(timezone.utc))
        # The task above was seeded into an original trusted fixture database.
        # Scope explicit adoption to this fixture's host construction.
        with patch.dict(os.environ, ASSISTHUB_MEMORY_ADOPT_CURRENT='1'):
            self.core=CoreServer(self.root/'core.db',self.root/'blobs',self.root/'worker.sock',
                host_socket_path=self.root/'host.sock',service_scopes={},student_pack=self.config,
                student_turn_verifier=StudentCreateIntentVerifier(self.verifier),
                moodle_gateway_factory=gateway,moodle_gateway_owner_ref='legacy')
        self.core.start();self.addCleanup(self.core.stop)
        fixture=self
        class RecordingClient(CoreClient):
            def ingest(inner,envelope):
                receipt=super().ingest(envelope)
                fixture.ingests.append(dict(envelope=copy.deepcopy(envelope),receipt=copy.deepcopy(receipt)))
                return receipt
            def service(inner,domain,operation,args=None,*,scope=None):
                fixture.submissions.append(copy.deepcopy(args))
                if fixture.before_submit:fixture.before_submit(args)
                return super().service(domain,operation,args,scope=scope)
        self.client=RecordingClient(self.root/'host.sock')
        self.moodle=MoodleCorePort(self.core,owner='legacy',binding_ref=school_binding(self.core,'legacy'))
        self.assembly=StudentHostAssembly(self.core.store,self.config,host_socket=str(self.root/'host.sock'),
            verifier=self.verifier,moodle_port=self.moodle,client=self.client)
        self.broker=SchoolBroker(self.core.store,self.verifier,provider_env={},spool_dir=self.root/'usage',student=self.assembly)
        self.args={'school_selector':'school','task_id':self.task['task_id']}
        self.event={'sender':'owner','chat':'chat','profile':'secretary-school','event_id':'U6-successor-original',
            'text':'/student deadline school '+self.task['task_id']}

    def submit(self,credential=None):
        credential=credential or self.signer.issue(self.event,'submit_student_deadline',self.args)
        return asyncio.run(self.broker.call('submit_student_deadline',self.args,credential))

    def task_now(self):
        with self.core.store._lock:
            return dict(self.core.store.conn.execute('SELECT * FROM tasks WHERE task_id=?',(self.task['task_id'],)).fetchone())

    def checkpoint(self):
        paths=list((self.root/'checkpoints').glob('*.json'))
        self.assertEqual(len(paths),1)
        return paths[0],paths[0].read_bytes()

    def verify_applied(self,result):
        from adapters.moodle_gateway.contract import to_material_ref
        self.assertIs(result['applied'],True,result)
        self.assertEqual(self.task_now()['due_at'],'2026-10-15T04:00:00+00:00')
        self.assertEqual(self.task_now()['version'],2)
        self.assertEqual(len(self.native_records),1)
        self.assertEqual(self.native_records[0]['request']['params'],dict(object_ref=self.ref.to_moodle_ref(),freshness='current'))
        native=json.loads(self.native_records[0]['stdout'])
        date=next(part for part in native['data']['content']['components'] if part['name']=='dates')['evidence_refs'][0]
        self.assertEqual(date['source_ref'],self.ref.to_moodle_ref())
        self.assertEqual(native['data']['content']['assignment_ref'],dict(self.ref.to_moodle_ref(),kind='assignment',object_id=101))
        envelope=self.ingests[0]['envelope'];receipt=self.ingests[0]['receipt']
        c.validate_receipt(receipt)
        self.assertEqual(receipt['idempotency_key'],envelope['idempotency_key'])
        self.assertEqual(receipt['content_hash'],c.content_hash(envelope['payload']))
        with self.core.store._lock:
            row,payload=self.assembly._source(self.core.store.conn,receipt['receipt_id'])
            count=self.core.store.conn.execute('SELECT count(*) FROM interpretation_receipts').fetchone()[0]
        self.assertEqual(count,1)
        observation=payload['school_observation']
        self.assertEqual(observation['ref'],self.ref.to_dict())
        self.assertEqual(observation['source_ref'],self.ref.to_moodle_ref())
        material=observation['material_refs'][0]
        self.assertEqual(material['kind'],'web_snapshot');self.assertEqual(material['mime'],'text/html')
        self.assertEqual(material['source_ref'],date['source_ref']);self.assertEqual(material['sha256'],date['sha256'])
        self.assertEqual(material['blob_ref'],'blob:'+date['sha256'])
        durable=self.core.moodle_gateway.core.read_blob(to_material_ref(dict(date,blob_ref=material['blob_ref'])))
        self.assertEqual(hashlib.sha256(durable).hexdigest(),date['sha256'])
        self.assertIn(b'2026-10-15T04:00:00Z',durable)
        proposal=self.submissions[0]
        c.validate_interpretation_proposal(proposal)
        self.assertEqual(proposal['observation_refs'],[dict(source=row['source'],idempotency_key=row['idempotency_key'],
            version=row['version'],content_hash=row['content_hash'])])
        self.assertEqual(proposal['expected_versions'],[dict(object_kind='task',object_id=self.task['task_id'],version=1)])
        self.assertEqual(proposal['effects'],[dict(type='reschedule_task',args=dict(task_id=self.task['task_id'],
            due='2026-10-15T04:00:00+00:00',expected_version=1))])
        print('U6_SUCCESSOR_CONFIRMED '+json.dumps(dict(school_ref=observation['ref'],material=material,
            source_receipt=receipt,proposal=proposal,apply_receipt=result,task=self.task_now())),flush=True)

    def test_successor_signed_default_real_native_to_D18_apply_and_original_replay(self):
        from adapters.secretary_school.provider import MoodleProvider
        self.assertIs(self.assembly.provider_factory,MoodleProvider)
        result=self.submit();self.verify_applied(result)
        path,before=self.checkpoint()
        self.core.store.command('reschedule_task',dict(task_id=self.task['task_id'],due='2026-10-20',expected_version=2))
        replay=self.submit()
        self.assertEqual(replay,result)
        self.assertEqual(self.submissions,[self.submissions[0],self.submissions[0]])
        self.assertEqual(path.read_bytes(),before);self.assertEqual(len(self.native_records),1)
        self.assertEqual(self.task_now()['version'],3);self.assertEqual(self.task_now()['due_at'],'2026-10-20')

    def test_successor_replay_requires_current_adapter_and_core_grants(self):
        result=self.submit();self.verify_applied(result)
        path,before=self.checkpoint()
        self.core.services.student_deadline.student_pack['school_grants']['school']['operations']=[]
        self.assertFalse(self.submit()['applied']);self.assertEqual(len(self.native_records),1)
        self.assertEqual(self.submissions[-1],self.submissions[0]);self.assertEqual(path.read_bytes(),before)
        self.assembly.deadlines['school'].grant['operations']=[]
        count=len(self.submissions)
        self.assertEqual(self.submit()['reason'],'student_grant_denied')
        self.assertEqual(len(self.submissions),count);self.assertEqual(self.task_now()['version'],2)

    def test_successor_missing_unknown_or_stale_binding_refuses_before_native(self):
        from adapters.secretary_school.service import StudentHostAssembly
        for change in ('mapping','term','cohort','authority','version','operation'):
            config=copy.deepcopy(self.config)
            if change=='mapping':config['deadline_bindings']=[]
            if change in ('term','cohort'):config['deadline_bindings'][0]['school_ref'][change+'_ref']=None
            if change=='authority':config['deadline_bindings'][0]['deadline_authority']='unknown'
            if change=='version':config['deadline_bindings'][0]['authority_task_version']=2
            if change=='operation':config['school_grants']['school']['operations']=[]
            self.broker.student=StudentHostAssembly(self.core.store,config,host_socket=str(self.root/'host.sock'),
                verifier=self.verifier,moodle_port=self.moodle,client=self.client)
            with self.subTest(change=change):self.assertFalse(self.submit()['applied'])
        bad=copy.deepcopy(self.config);bad['deadline_bindings'][0]['school_ref']['account_ref']='foreign'
        with self.assertRaises(ValueError):StudentHostAssembly(self.core.store,bad,host_socket=str(self.root/'host.sock'),
            verifier=self.verifier,moodle_port=self.moodle,client=self.client)
        self.assertEqual(self.native_records,[]);self.assertEqual(self.submissions,[])
        self.assertEqual(self.task_now()['version'],1)

    def test_successor_wrong_native_identity_or_partial_unknown_dates_never_proposes(self):
        from adapters.secretary_school.service import StudentHostAssembly
        for mode in ('wrong','partial','unknown'):
            config=copy.deepcopy(self.config)
            if mode=='wrong':config['deadline_bindings'][0]['school_ref']['object_id']=999
            self.node.env['SYNTHETIC_MODE']=mode
            self.broker.student=StudentHostAssembly(self.core.store,config,host_socket=str(self.root/'host.sock'),
                verifier=self.verifier,moodle_port=self.moodle,client=self.client)
            with self.subTest(mode=mode):self.assertFalse(self.submit()['applied'])
        self.assertEqual(self.submissions,[]);self.assertEqual(self.ingests,[])
        self.assertEqual(self.task_now()['version'],1)
        self.assertEqual(list((self.root/'checkpoints').glob('*.json')),[])

    def test_successor_manual_authority_refuses_native_lms_replacement(self):
        from adapters.secretary_school.service import StudentHostAssembly
        config=copy.deepcopy(self.config);config['deadline_bindings'][0]['deadline_authority']='manual'
        self.broker.student=StudentHostAssembly(self.core.store,config,host_socket=str(self.root/'host.sock'),
            verifier=self.verifier,moodle_port=self.moodle,client=self.client)
        result=self.submit()
        self.assertFalse(result['applied']);self.assertEqual(self.submissions,[])
        self.assertEqual(self.task_now()['version'],1)
        self.assertEqual(list((self.root/'checkpoints').glob('*.json')),[])

    def test_successor_task_change_during_native_read_rechecks_pin_before_proposal(self):
        def manual():self.core.store.command('reschedule_task',dict(task_id=self.task['task_id'],due='2026-10-20',expected_version=1))
        self.after_native=manual
        result=self.submit()
        self.assertEqual(result['reason'],'student_deadline_authority_stale')
        self.assertEqual(self.submissions,[]);self.assertEqual(self.task_now()['version'],2)
        self.assertEqual(list((self.root/'checkpoints').glob('*.json')),[])

    def test_successor_unapplied_task_CAS_retry_preserves_exact_original_proposal(self):
        def manual(proposal):
            self.core.store.command('reschedule_task',dict(task_id=self.task['task_id'],due='2026-10-20',expected_version=1))
            self.before_submit=None
        self.before_submit=manual
        result=self.submit();self.assertFalse(result['applied'],result)
        path,before=self.checkpoint()
        original=copy.deepcopy(self.submissions[0])
        self.assertFalse(self.submit()['applied'])
        self.assertEqual(self.submissions,[original,original]);self.assertEqual(path.read_bytes(),before)
        self.assertEqual(len(self.native_records),1);self.assertEqual(self.task_now()['version'],2)

    def test_successor_unapplied_stale_source_retry_never_refreshes_key_or_evidence(self):
        def stale(proposal):
            with self.core.store._lock:
                row=self.core.store.conn.execute('SELECT * FROM source_events WHERE idempotency_key=? AND version=?',
                    (proposal['observation_refs'][0]['idempotency_key'],1)).fetchone()
            payload=json.loads(row['payload_json']);payload['coverage_gaps']=['synthetic source invalidation']
            self.core.store.ingest(c.make_envelope('moodle',row['source_event_id'],row['kind'],payload,datetime.now(timezone.utc).isoformat()))
            self.before_submit=None
        self.before_submit=stale
        result=self.submit();self.assertFalse(result['applied'],result)
        path,before=self.checkpoint();original=copy.deepcopy(self.submissions[0])
        self.assertFalse(self.submit()['applied'])
        self.assertEqual(self.submissions,[original,original]);self.assertEqual(path.read_bytes(),before)
        self.assertEqual(len(self.native_records),1);self.assertEqual(self.task_now()['version'],1)


class UMemoryStartupTests(unittest.TestCase):
    """Replacement entry, real Core sockets; only OS user lookup is synthetic."""
    def setUp(self):
        from adapters.secretary_school import core_runtime
        self.tmp=tempfile.TemporaryDirectory(prefix='U-memory-',dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.bindings={
            'writer':{'owner_ref':'synthetic-owner','scope':'work:school','read':True,'write':True},
            'reader':{'owner_ref':'synthetic-owner','scope':'work:school','read':True,'write':False},
            'write-only':{'owner_ref':'synthetic-owner','scope':'work:school','read':False,'write':True}}
        self.memory=self.root/'memory.json'
        self.memory.write_text(json.dumps({'memory_bindings':self.bindings}));self.memory.chmod(0o600)
        self.provider=self.root/'provider.env'
        self.provider.write_text('# synthetic; no provider calls\n');self.provider.chmod(0o600)
        self.key=self.root/'turn.key';self.key.write_bytes(b'x'*32);self.key.chmod(0o600)
        (self.root/'release').mkdir(mode=0o700)
        self.config={'source_root':str(Path(core_runtime.__file__).resolve().parents[2]),
            'school_user':'synthetic-lower-uid-fixture','core_turn_key_file':str(self.key),
            'owner':'owner','chat':'chat','provider_env_file':str(self.provider),
            'release':{'root':str(self.root/'release'),'targets':{},
                'hermes_python':'unavailable','hermes_source':'unavailable',
                'tools':[],'scenario_command':system_probe_command('true')},
            'core':{'db':str(self.root/'core.db'),'blobs':str(self.root/'blobs'),
                'socket':str(self.root/'worker.sock'),'host_socket':str(self.root/'host.sock')},
            'broker_socket':str(self.root/'broker.sock'),'usage_spool':str(self.root/'usage')}
        self.path=self.root/'runtime.json'

    def assert_preallocation_refusal(self, memory_path, *, cli, config=None):
        from unittest.mock import patch
        from types import SimpleNamespace
        from adapters.secretary_school import core_runtime
        config=config or self.config
        self.path.write_text(json.dumps(config));self.path.chmod(0o600)
        original_stat=Path.stat;original_read=Path.read_text;access=[]
        def stat(node,*args,**kwargs):
            if node==self.provider:
                access.append('provider-stat');raise AssertionError('provider access before memory refusal')
            return original_stat(node,*args,**kwargs)
        def read(node,*args,**kwargs):
            if node==self.provider:
                access.append('provider-read');raise AssertionError('provider access before memory refusal')
            return original_read(node,*args,**kwargs)
        def forbidden(name):
            def call(*args,**kwargs):
                access.append(name);raise ValueError(name+' before memory refusal')
            return call
        with patch.dict(os.environ,{'ASSISTHUB_CORE_MEMORY_CONFIG':str(memory_path)},clear=True), \
             patch.object(Path,'stat',stat),patch.object(Path,'read_text',read), \
             patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)), \
             patch.object(core_runtime,'load_key',forbidden('key')), \
             patch('assisthub_core.store.Store',forbidden('Store')):
            if cli:self.assertEqual(core_runtime.main(['--config',str(self.path)]),78)
            else:
                with self.assertRaises((ValueError,OSError)):
                    core_runtime.build_runtime(config,provider_env={})
        self.assertEqual(access,[])
        self.assertFalse(Path(self.config['core']['db']).exists())

    def invalid_paths(self):
        broken=self.root/'broken.json';broken.write_text('{broken')
        empty=self.root/'empty.json';empty.write_text('{"memory_bindings":{}}')
        duplicate=self.root/'duplicate.json';duplicate.write_text('{"memory_bindings":{},"memory_bindings":{}}')
        grant=self.root/'grant.json';grant.write_text('{"memory_bindings":{"x":{"owner_ref":"o","scope":"shared","read":1,"write":false}}}')
        envelope=self.root/'envelope.json';envelope.write_text('{"memory_bindings":{},"unexpected":true}')
        unsafe=self.root/'unsafe.json';unsafe.write_bytes(self.memory.read_bytes());unsafe.chmod(0o666)
        link=self.root/'link.json';link.symlink_to(self.memory)
        return ('',' ','relative.json',self.root/'missing.json',broken,empty,duplicate,grant,envelope,unsafe,link)

    def test_malformed_memory_cli_precedes_provider_key_and_store(self):
        for path in self.invalid_paths():
            with self.subTest(path=str(path)):self.assert_preallocation_refusal(path,cli=True)

    def test_malformed_memory_direct_build_precedes_key_and_store(self):
        for path in self.invalid_paths():
            with self.subTest(path=str(path)):self.assert_preallocation_refusal(path,cli=False)

    def test_configured_memory_requires_distinct_nonempty_host_and_worker_before_allocation(self):
        alias=self.root/'worker-alias';alias.symlink_to(self.config['core']['socket'])
        for field,value in (('host_socket',None),('host_socket',''),('host_socket',' '),
                ('host_socket',self.config['core']['socket']),('host_socket',str(alias)),
                ('socket',None),('socket',''),('socket',' ')):
            config=copy.deepcopy(self.config);config['core'][field]=value
            for cli in (True,False):
                with self.subTest(field=field,value=value,cli=cli):
                    self.assert_preallocation_refusal(self.memory,cli=cli,config=config)

    def start_main(self, *, configured):
        import time
        from assisthub_core.core_protocol import CoreClient,CoreUnavailable
        repository=Path(__file__).resolve().parents[3]
        self.path.write_text(json.dumps(self.config));self.path.chmod(0o600)
        # No substituted builder, factory, verifier, provider, dispatch or receipt.
        # Only getpwnam supplies a declared lower OS-UID fixture. No discovery
        # targets/scenario calls are made against this empty synthetic database.
        script='''
import importlib,json,os,sys
from types import SimpleNamespace
from unittest.mock import patch
from adapters.secretary_school import core_runtime
names=('adapters.secretary_school.core_runtime','adapters.secretary_school.runtime',
       'adapters.secretary_school.broker','adapters.secretary_school.turn_auth',
       'assisthub_core.server','assisthub_core.store','assisthub_core.memory_service')
print('U_MEMORY_ORIGINS '+json.dumps({n:importlib.import_module(n).__file__ for n in names}),flush=True)
with patch.object(core_runtime.pwd,'getpwnam',return_value=SimpleNamespace(pw_uid=os.geteuid()+10000)):
    raise SystemExit(core_runtime.main(sys.argv[1:]))
'''
        env={'PATH':os.environ['PATH'],'PYTHONPATH':str(repository)+os.pathsep+str(repository/'core'),
             'PYTHONDONTWRITEBYTECODE':'1'}
        if configured:env['ASSISTHUB_CORE_MEMORY_CONFIG']=str(self.memory)
        process=subprocess.Popen([os.sys.executable,'-B','-c',script,'--config',str(self.path)],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
            env=env,cwd=str(self.root))
        def stop():
            if process.poll() is None:process.terminate()
            stdout,stderr=process.communicate(timeout=8)
            print(stdout,end='',flush=True);print('U_MEMORY_MAIN_EXIT '+str(process.returncode)+' '+stderr,flush=True)
            self.assertEqual(process.returncode,0,stderr)
            origins=json.loads(stdout.split('U_MEMORY_ORIGINS ',1)[1].splitlines()[0])
            for name,path in origins.items():self.assertTrue(Path(path).resolve().is_relative_to(repository),name)
        self.addCleanup(stop)
        host=CoreClient(self.config['core']['host_socket'],timeout=0.3)
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            if process.poll() is not None:
                self.fail('actual replacement main exited before sockets became ready')
            try:
                host.call('ping',{})
                if Path(self.config['broker_socket']).exists():return host,CoreClient(self.config['core']['socket'])
            except CoreUnavailable:pass
            time.sleep(0.02)
        self.fail('actual replacement main readiness timeout')

    def test_actual_main_configured_memory_read_write_and_selector_denials(self):
        from assisthub_core.core_protocol import CoreError
        host,public=self.start_main(configured=True)
        args={'subject_key':'synthetic-topic','summary':'Synthetic remembered fact','request_key':'memory:one'}
        try:result=host.memory('upsert_context',args,selector='writer')
        except CoreError as exc:self.fail('replacement entry dropped configured memory: '+str(exc))
        self.assertTrue(result)
        snapshot=host.memory('get_memory_snapshot',selector='reader')
        self.assertIn('Synthetic remembered fact',json.dumps(snapshot))
        for client,operation,params,selector in ((host,'upsert_context',dict(args,request_key='memory:denied'),'reader'),
                (host,'get_context',{},'write-only'),(host,'get_context',{},'unknown'),
                (public,'upsert_context',dict(args,request_key='memory:public'),'writer'),
                (host,'get_context',{'owner_ref':'foreign'},'reader')):
            with self.subTest(operation=operation,selector=selector),self.assertRaises(CoreError):
                client.memory(operation,params,selector=selector)
        self.assertEqual(host.memory('get_memory_snapshot',selector='reader'),snapshot)

    def test_actual_main_absent_memory_remains_unconfigured(self):
        from assisthub_core.core_protocol import CoreError
        host,public=self.start_main(configured=False)
        for client in (host,public):
            with self.assertRaises(CoreError):client.memory('get_context',selector='writer')
        from adapters.secretary_school.core_runtime import load_runtime_memory_bindings
        from unittest.mock import patch
        with patch.dict(os.environ,{},clear=True):self.assertIsNone(load_runtime_memory_bindings(self.config))


if __name__=='__main__':unittest.main()
