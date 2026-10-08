"""Actual socket transport; EPERM remains an error, never a fallback/skip."""
import asyncio
import importlib
from pathlib import Path
import tempfile
import subprocess
import os
import sys
import json
import unittest
import copy
import io
from types import SimpleNamespace
from unittest.mock import Mock, patch
from adapters.secretary_school.tests import test_runtime as runtime_tests


class BrokerSocketTests(unittest.TestCase):
    setUp = runtime_tests.RuntimeTests.setUp
    call = runtime_tests.RuntimeTests.call
    def test_authenticated_mcp_over_actual_unix_transport(self):
        path=Path(__file__).resolve().parents[1]/'broker.py'
        self.assertTrue(path.is_file(),'broker transport missing')
        transport=importlib.import_module('adapters.secretary_school.broker')
        from adapters.secretary_school.runtime import AuthenticatedBridge
        server=transport.BrokerServer(self.root/'broker.sock',self.broker,school_uid=__import__('os').geteuid())
        server.start(); self.addCleanup(server.stop)

        key=self.root/'turn.key';key.write_bytes(self.key);key.chmod(0o600)
        env=dict(os.environ,SCHOOL_TURN_KEY_FILE=str(key),SCHOOL_OWNER_ID='owner',SCHOOL_CHAT_ID='chat',
            SCHOOL_BROKER_SOCKET=str(self.root/'broker.sock'),PYTHONPATH=str(Path(__file__).resolve().parents[3])+':'+str(Path(importlib.import_module('assisthub_core.store').__file__).resolve().parents[1]))
        def mcp(name,args):
            request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}}
            run=subprocess.run([sys.executable,'-B','-m','adapters.secretary_school.mcp_runtime'],env=env,
                input=json.dumps(request)+'\n',capture_output=True,text=True,timeout=120)
            self.assertEqual(run.returncode,0,run.stderr)
            return json.loads(json.loads(run.stdout)['result']['content'][0]['text'])
        args={'_school_turn':self.signer.issue(self.event,'enroll_learning_book',{})}
        result=mcp('enroll_learning_book',args)
        self.assertEqual(result['status'],'ok',result);eid=result['data']['enrollment_id']
        args={'enrollment_id':eid,'batch_limit':1}
        credential=self.signer.issue(self.event,'study_book',args)
        result=mcp('study_book',dict(args,_school_turn=credential))
        self.assertEqual(result['data']['committed_units'],1,result)
        self.assertEqual(mcp('study_book',dict(args,_school_turn=credential))['status'],'failed')


class U5StudentSocketTests(unittest.TestCase):
    """Actual signed broker -> Student -> immutable Core host socket/writer."""
    def setUp(self):
        from assisthub_core.server import CoreServer
        from adapters.secretary_school.core_runtime import StudentCreateIntentVerifier
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        from adapters.secretary_school.service import StudentHostAssembly
        from adapters.secretary_school.runtime import SchoolBroker
        from adapters.secretary_school.broker import BrokerServer, BrokerClient
        archive=Path('/tmp/assisthub-i0-d18-20261008/U5-construction-dependency-9b1f3a3a/core/assisthub_core').resolve()
        adapter=Path(__file__).resolve().parents[1]
        for name in ('admin_cases','store','service_host','server'):
            module=importlib.import_module('assisthub_core.'+name)
            self.assertTrue(Path(module.__file__).resolve().is_relative_to(archive),module.__file__)
        for name in ('broker','runtime','service'):
            module=importlib.import_module('adapters.secretary_school.'+name)
            self.assertEqual(Path(module.__file__).resolve().parent,adapter)
        self.tmp=tempfile.TemporaryDirectory(prefix='U5-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.now=1000
        self.signer=TurnSigner(b'u'*32,owner='owner',chat='chat',clock=lambda:self.now)
        self.verifier=TurnVerifier(b'u'*32,owner='owner',chat='chat',clock=lambda:self.now)
        self.config={'checkpoint_dir':str(self.root/'checkpoints'),
            'school_grants':{'school':{'owner_ref':'legacy','scope':'shared','operations':['submit_student_deadline'],
                                      'site_ref':'synthetic-site','account_ref':'synthetic-account'}},
            'admin_grants':{'admin':{'owner_ref':'legacy','scope':'shared',
                'operations':['create_admin_case','read_admin_case'], 'mail_account_ref':'student@example.test'}},
            'deadline_bindings':[]}
        gateway=SimpleNamespace(host={'site_ref':'synthetic-site','account_ref':'synthetic-account'})
        self.core=CoreServer(self.root/'core.db',self.root/'blobs',self.root/'c.sock',
            host_socket_path=self.root/'h.sock',p34_key=b'p'*32,student_pack=self.config,
            student_turn_verifier=StudentCreateIntentVerifier(self.verifier),
            moodle_gateway_factory=lambda *args,**kwargs:gateway)
        self.core.start();self.addCleanup(self.core.stop)
        self.student=StudentHostAssembly(self.core.store,self.config,host_socket=str(self.root/'h.sock'),
                                         verifier=self.verifier,moodle_port=None)
        broker=SchoolBroker(self.core.store,self.verifier,provider_env={},spool_dir=self.root/'usage',student=self.student)
        self.server=BrokerServer(self.root/'b.sock',broker,school_uid=os.geteuid())
        self.server.start();self.addCleanup(self.server.stop)
        self.client=BrokerClient(self.root/'b.sock',timeout=5)
        self.args={'admin_selector':'admin','kind':'application','subject':'Synthetic student request'}
        self.event={'sender':'owner','chat':'chat','profile':'secretary-school','event_id':'U5-original-event',
            'text':'/student case create admin '+json.dumps({k:self.args[k] for k in ('kind','subject')})}

    def count(self):
        with self.core.store._lock:
            return self.core.store.conn.execute('SELECT count(*) FROM cases').fetchone()[0]

    def create(self, credential=None):
        credential=credential or self.signer.issue(self.event,'create_admin_case',self.args)
        return self.client.call_sync('create_admin_case',self.args,credential)

    def test_signed_create_consumable_read_and_renewed_same_event_no_extra_case(self):
        original=self.signer.issue(self.event,'create_admin_case',self.args)
        receipt=self.create(original)
        self.assertIs(receipt['applied'],True);self.assertIsNone(receipt['reason'])
        self.assertEqual({k:receipt['case'][k] for k in ('kind','subject','lifecycle','outcome','version')},
            dict(kind=self.args['kind'],subject=self.args['subject'],lifecycle='open',outcome=None,version=1))
        self.assertEqual(self.count(),1)
        self.assertEqual(self.create(original)['status'],'failed')
        self.now+=1
        renewed=self.signer.issue(self.event,'create_admin_case',self.args)
        self.assertNotEqual(original['claims']['nonce'],renewed['claims']['nonce'])
        self.assertGreater(renewed['claims']['issued'],original['claims']['issued'])
        self.assertEqual(self.create(renewed),receipt);self.assertEqual(self.count(),1)
        args={'admin_selector':'admin','case_id':receipt['case']['case_id']}
        event=dict(self.event,event_id='U5-read-event',text='/student case read admin '+args['case_id'])
        view=self.client.call_sync('read_admin_case',args,self.signer.issue(event,'read_admin_case',args))
        self.assertEqual(view['case'],receipt['case']);self.assertIsNone(view['phase'])
        self.assertEqual(view['gaps'],['admin_phase_unavailable']);self.assertEqual(self.count(),1)

    def test_expiry_and_current_core_grant_refuse_replay_without_extra_case(self):
        receipt=self.create();self.assertIs(receipt['applied'],True)
        expired=self.signer.issue(self.event,'create_admin_case',self.args)
        self.now+=301
        self.assertEqual(self.create(expired)['status'],'failed');self.assertEqual(self.count(),1)
        self.core.services.student_admin.student_pack['admin_grants']['admin']['operations']=['read_admin_case']
        renewed=self.signer.issue(self.event,'create_admin_case',self.args)
        failure=self.create(renewed)
        self.assertIs(failure['applied'],False);self.assertEqual(failure['reason'],'student_admin_unconfigured')
        self.assertEqual(self.count(),1)


class U5StudentResponseTests(unittest.TestCase):
    """Finite synthetic wire controls using actual existing business rows."""
    def setUp(self):
        from assisthub_core.store import Store
        from assisthub_core import cases
        self.tmp=tempfile.TemporaryDirectory(prefix='U5-shape-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.store=Store(self.root/'core.db',self.root/'blobs');self.addCleanup(self.store.close)
        self.intent={'admin_selector':'admin','kind':'application','subject':'Synthetic request'}
        self.create=self.store.command('record_case',dict(kind='application',subject='Synthetic request',
            lifecycle='open',outcome=None,request_key='U5-shape-case'))
        self.case=self.create['case']
        self.task=self.store.command('record_task',{'title':'Supplement','request_key':'U5-task'})['task']
        waiting=self.store.command('record_waiting',{'subject':self.case['subject'],'counterparty':'University',
                                                   'request_key':'U5-waiting'})['waiting']
        self.waiting=self.store.command('update_waiting',{'waiting_id':waiting['waiting_id'],
            'expected_version':waiting['version'],'status':'needs_more'})['waiting']
        args=cases.admin_phase_context_args(self.case['case_id'],'processing',source_ref='synthetic-source',
                                            expected_version=0,request_key='U5-phase')
        self.context=self.store.command('upsert_context',args)['context']
        self.phase_link=self.link('context',self.context['context_id'],'admin_phase')
        self.args={'admin_selector':'admin','case_id':self.case['case_id'],'expected_case_version':1,
                   'expected_phase_version':0,'receipt_id':'synthetic-receipt'}

    def link(self, kind, identity, relation_type):
        return {'relation_id':'synthetic-'+kind,'case_id':self.case['case_id'],'object_kind':kind,
                'object_id':identity,'relation_type':relation_type,'source_ref':'synthetic-source',
                'created_at':self.case['created_at']}

    def wire(self, name, args, result):
        from adapters.secretary_school.broker import BrokerClient
        connection=Mock();connection.__enter__=Mock(return_value=connection);connection.__exit__=Mock(return_value=False)
        connection.makefile.return_value=io.BytesIO(json.dumps(result).encode()+b'\n')
        with patch('adapters.secretary_school.broker.socket.socket',return_value=connection):
            return BrokerClient('/synthetic/broker').call_sync(name,args,{})

    def phase_receipt(self, phase):
        result={'applied':True,'reason':None,'case':copy.deepcopy(self.case),
                'phase_context':dict(self.context,summary=phase),'relations':[self.phase_link]}
        if phase in ('decided','closed'):
            result['case'].update(version=2,outcome='granted')
        if phase=='closed':result['case']['lifecycle']='closed'
        return result

    def test_finite_business_shapes_create_read_phase_supplement_decision_close_deadline(self):
        self.assertEqual(self.wire('create_admin_case',self.intent,self.create),self.create)
        normalized=dict(self.intent,subject=' Synthetic   request ')
        self.assertEqual(self.wire('create_admin_case',normalized,self.create),self.create)
        read={'case':self.case,'phase':'processing','phase_context':self.context,'relations':[self.phase_link],
              'steps':[],'gaps':[]}
        self.assertEqual(self.wire('read_admin_case',self.args,read),read)
        for operation,phase,args in (('set_admin_phase','processing',dict(self.args,phase='processing')),
                ('decide_admin_case','decided',dict(self.args,outcome='granted')),
                ('close_admin_case','closed',self.args)):
            result=self.phase_receipt(phase)
            self.assertEqual(self.wire(operation,args,result),result)
        supplement=self.phase_receipt('needs_more')
        supplement.update(task=self.task,waiting=self.waiting)
        supplement['relations'] += [self.link('task',self.task['task_id'],'admin_supplement'),
                                    self.link('waiting',self.waiting['waiting_id'],'admin_supplement')]
        self.assertEqual(self.wire('request_admin_supplement',self.args,supplement),supplement)
        read.update(steps=[{'object_kind':'task','item':self.task}],relations=supplement['relations'])
        self.assertEqual(self.wire('read_admin_case',self.args,read),read)
        child=self.store.command('reschedule_task',{'task_id':self.task['task_id'],'expected_version':1,'due':'2026-10-10'})
        deadline={'applied':True,'reason':None,'request_key':'student-deadline:'+'a'*64,
            'proposal_hash':'b'*64,'effects':[{'index':0,'type':'reschedule_task','receipt':child}]}
        self.assertEqual(self.wire('submit_student_deadline',{'task_id':self.task['task_id']},deadline),deadline)

    def test_malformed_unknown_and_foreign_create_responses_rejected(self):
        invalid=[None,[],{}, {'status':'ok'}, {'applied':True},
            dict(self.create,status='ok'),dict(self.create,reason='failed'),dict(self.create,applied=1),
            {'applied':True,'reason':None,'task':self.task},
            {'applied':False,'reason':'invented'}, {'applied':False,'reason':'version_conflict','case':self.case},
            {'applied':False,'status':'ok','reason':'student_admin_unconfigured'}]
        for patch_case in ({'subject':'foreign intent'},{'kind':'foreign_kind'}, {'lifecycle':'closed'},
                           {'outcome':'granted'},{'version':True},{'case_id':''},{'owner_ref':''}):
            invalid.append(dict(self.create,case=dict(self.case,**patch_case)))
        missing=copy.deepcopy(self.create);missing['case'].pop('updated_at');invalid.append(missing)
        for index,result in enumerate(invalid):
            with self.subTest(index=index),self.assertRaisesRegex(ValueError,'invalid_school_response'):
                self.wire('create_admin_case',self.intent,result)

    def test_operation_target_phase_cas_and_link_mismatches_rejected(self):
        read={'case':self.case,'phase':None,'phase_context':None,'relations':[],'steps':[],
              'gaps':['admin_phase_unavailable']}
        decided=self.phase_receipt('decided')
        invalid=[('read_admin_case',dict(self.args,case_id='foreign'),read),
            ('read_admin_case',self.args,self.create),('create_admin_case',self.intent,read),
            ('set_admin_phase',dict(self.args,phase='processing'),decided),
            ('set_admin_phase',dict(self.args,phase='decided'),decided),
            ('decide_admin_case',dict(self.args,outcome='rejected'),decided),
            ('decide_admin_case',dict(self.args,outcome='granted',expected_case_version=9),decided),
            ('close_admin_case',self.args,decided),
            ('request_admin_supplement',self.args,self.phase_receipt('needs_more'))]
        wrong=copy.deepcopy(decided);wrong['relations'][0]['object_id']='foreign-context'
        invalid.append(('decide_admin_case',dict(self.args,outcome='granted'),wrong))
        wrong=copy.deepcopy(decided);wrong['phase_context']['owner_ref']='foreign-owner'
        invalid.append(('decide_admin_case',dict(self.args,outcome='granted'),wrong))
        child={'applied':True,'reason':None,'task':dict(self.task,version=2,due_at='2026-10-10',due_kind='date')}
        deadline={'applied':True,'reason':None,'request_key':'student-deadline:'+'a'*64,'proposal_hash':'b'*64,
                  'effects':[{'index':0,'type':'complete_task','receipt':child}]}
        invalid.append(('submit_student_deadline',{'task_id':self.task['task_id']},deadline))
        foreign=copy.deepcopy(deadline);foreign['effects'][0]['type']='reschedule_task'
        invalid.append(('submit_student_deadline',{'task_id':'foreign-task'},foreign))
        wrong_hash=copy.deepcopy(foreign);wrong_hash['proposal_hash']='sha256:'+'b'*64
        invalid.append(('submit_student_deadline',{'task_id':self.task['task_id']},wrong_hash))
        for index,(name,args,result) in enumerate(invalid):
            with self.subTest(index=index),self.assertRaisesRegex(ValueError,'invalid_school_response'):
                self.wire(name,args,result)

    def test_known_refusals_are_only_failures_and_unknown_status_shapes_reject(self):
        from adapters.secretary_school.runtime import refused
        for result in (refused(),{'applied':False,'reason':'student_grant_denied'},
                {'applied':False,'status':'unavailable','reason':'student_admin_unconfigured'},
                {'applied':False,'status':'unavailable','reason':'student_pack_unconfigured'}):
            self.assertEqual(self.wire('create_admin_case',self.intent,result),result)
            self.assertTrue(result.get('applied') is False or result.get('status')=='failed')
        for result in ({'status':'failed','data':None,'error':'unknown'},
                       {'status':'unavailable','reason':'student_admin_unconfigured'},
                       {'applied':False,'reason':'student_grant_denied','case':self.case}):
            with self.subTest(result=result),self.assertRaisesRegex(ValueError,'invalid_school_response'):
                self.wire('create_admin_case',self.intent,result)
