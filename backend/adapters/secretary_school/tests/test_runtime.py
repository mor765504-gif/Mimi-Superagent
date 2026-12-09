import asyncio
import base64
import copy
import hashlib
import importlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from assisthub_core.store import Store
from assisthub_core.learning.service import LearningService
from adapters.secretary_school.tests.test_reader import epub_bytes, pdf_bytes
from adapters.intelligence.openrouter_client import HTTPResponse
from adapters.secretary_school.notes import BOOK_NOTE_SCHEMA

REPO = Path(__file__).resolve().parents[3]


HERMES_SOURCE_ROOT = os.environ.get('HERMES_SOURCE_ROOT')
# The school_ingress plugin resolves identity through Hermes' own gateway package, which
# is not vendored here. Optional in CI; run with a pinned Hermes source tree.
requires_hermes = unittest.skipUnless(HERMES_SOURCE_ROOT, 'HERMES_SOURCE_ROOT not provided; needs the real Hermes gateway source')


def bound_source(**values):
    # Canonical identity fixture; native resolution is covered by the production-source tests.
    import sys
    if HERMES_SOURCE_ROOT and HERMES_SOURCE_ROOT not in sys.path: sys.path.insert(0, HERMES_SOURCE_ROOT)
    from gateway.session_identity import RoutingIdentity
    source=SimpleNamespace(**values)
    source._identity=RoutingIdentity(source.profile,source.profile,Path('/tmp'),Path('/tmp'),multiplexed=False)
    return source


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((REPO/'adapters/secretary_school/runtime.py').is_file(), 'runtime composition missing')
        self.runtime = importlib.import_module('adapters.secretary_school.runtime')
        self.auth = importlib.import_module('adapters.secretary_school.turn_auth')
        self.tmp = tempfile.TemporaryDirectory(dir='/tmp'); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.store = Store(self.root/'core.db', self.root/'blobs'); self.addCleanup(self.store.close)
        self.key = b'a' * 32
        self.signer = self.auth.TurnSigner(self.key, owner='owner', chat='chat')
        self.verifier = self.auth.TurnVerifier(self.key, owner='owner', chat='chat')
        self.calls = []
        async def transport(url, headers, body, timeout):
            self.calls.append(body)
            source = json.loads(body['messages'][1]['content'])['input']
            note = {key:None for key in BOOK_NOTE_SCHEMA['properties']}
            note.update(source_ref=source['source_ref'], locator=source['locator'], supporting_excerpt=source['text'],
                        disagreements=[], unknowns=[])
            return HTTPResponse(200, {'choices':[{'finish_reason':'stop','message':{'content':json.dumps(note)}}],
                                      'usage':{'prompt_tokens':4,'completion_tokens':8,'cost':0.001}})
        self.broker = self.runtime.SchoolBroker(self.store, self.verifier,
            provider_env={'LUNA_MODEL':'fixture/semantic','OPENROUTER_API_KEY':'synthetic'},
            spool_dir=self.root/'usage', transport=transport)
        self.event = dict(sender='owner',chat='chat',profile='secretary-school',event_id='m1',
                          text='把这本书给你学：秘书工作', upload={'suffix':'.epub','content_b64':base64.b64encode(epub_bytes()).decode()})

    def call(self, name, args, event=None):
        cred = self.signer.issue(event or self.event, name, args)
        return asyncio.run(self.broker.call(name, args, cred))

    def test_signed_turn_enroll_study_real_p2_usage_and_replay(self):
        result = self.call('enroll_learning_book', {})
        self.assertEqual(result['status'],'ok', result)
        eid = result['data']['enrollment_id']
        self.assertEqual(self.call('enroll_learning_book', {})['data']['enrollment_id'], eid)
        result = self.call('study_book', {'enrollment_id':eid,'batch_limit':1})
        self.assertEqual(result['data']['committed_units'],1, result)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],1)
        credential = self.signer.issue(self.event, 'get_learning_progress', {'enrollment_id':eid})
        self.assertEqual(asyncio.run(self.broker.call('get_learning_progress', {'enrollment_id':eid}, credential))['status'],'ok')
        self.assertEqual(asyncio.run(self.broker.call('get_learning_progress', {'enrollment_id':eid}, credential))['status'],'failed')

    def test_skill_draft_transport_timeout_and_unknown_no_retry(self):
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.assertEqual(self.call('study_book',{'enrollment_id':eid,'batch_limit':1})['status'],'ok')
        for outcome in ('ok','timeout'):
            with self.subTest(outcome=outcome):
                timeouts=[]
                async def transport(url,headers,body,timeout):
                    timeouts.append(timeout)
                    if outcome=='timeout':raise TimeoutError('offline timeout fixture')
                    payload=json.loads(body['messages'][1]['content'])['input']
                    draft={field:'fixture' for field in ('trigger','inputs','procedure','outputs',
                        'stop_rules','applicability','counterexample')}
                    draft.update(skill_id='fixture-skill',required_tools=[],provenance=payload['allowed_provenance'])
                    return HTTPResponse(200,{'choices':[{'finish_reason':'stop',
                        'message':{'content':json.dumps(draft)}}]})
                self.broker.transport=transport
                result=asyncio.run(self.broker.draft_candidate(eid,'Draft from the verified reading record.'))
                self.assertEqual(timeouts,[60])
                self.assertEqual(result['status'],'unknown' if outcome=='timeout' else 'ok',result)
                if outcome=='timeout':
                    self.assertIsNone(result['data'])
                    self.assertIn('p2_error:provider_execution_unknown',result['unknowns'])

    def pdf_cache_acceptance(self, raw, pages, target):
        from adapters.secretary_school.reader import PDF_CONVERTER
        source_hash=hashlib.sha256(raw).hexdigest()
        legacy='upload:'+source_hash
        self.broker.learning.register_artifact(legacy,source_hash,'Legacy cache','',[
            dict(unit_ref='legacy',locator=dict(format='pdf',page_index=0),text='Existing plain PDF text.')])
        event=dict(self.event,event_id='pdf-enroll',upload={'suffix':'.pdf',
            'content_b64':base64.b64encode(raw).decode()})
        result=self.call('enroll_learning_book',{},event)
        self.assertEqual(result['status'],'ok',result)
        eid=result['data']['enrollment_id']
        self.assertEqual(self.call('enroll_learning_book',{},event)['data']['enrollment_id'],eid)
        enrollment=self.store.conn.execute('SELECT * FROM school_enrollments WHERE id=?',(eid,)).fetchone()
        self.assertEqual(enrollment['revision'],source_hash)
        self.assertEqual(enrollment['artifact_ref'],legacy+':'+PDF_CONVERTER)
        units=self.store.conn.execute('SELECT * FROM school_units WHERE artifact_ref=? ORDER BY ordinal',
            (enrollment['artifact_ref'],)).fetchall()
        self.assertEqual(len(units),pages)
        self.assertEqual([json.loads(u['locator_json'])['page_index'] for u in units],list(range(pages)))
        cached=[]
        for unit in units:
            text=(self.root/'blobs'/unit['blob_hash']).read_text()
            locator=json.loads(unit['locator_json'])
            self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),locator['text_hash'])
            self.assertEqual(locator['content_format'],'markdown')
            self.assertEqual(locator['converter'],PDF_CONVERTER)
            cached.append(text)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_units WHERE artifact_ref=?',(legacy,)).fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_units').fetchone()[0],pages+1)
        study_event=dict(event,event_id='pdf-study',text='继续学习选定单元');study_event.pop('upload')
        args={'enrollment_id':eid,'unit_ref':units[target]['unit_ref'],'batch_limit':1}
        with patch.object(self.runtime,'read_book',side_effect=AssertionError('study cannot parse again')), \
             patch('markitdown.converters.PdfConverter.convert',side_effect=AssertionError('study cannot convert again')):
            result=self.call('study_book',args,study_event)
            self.assertEqual(result['data']['committed_units'],1,result)
            self.assertEqual(self.call('study_book',args,study_event)['data']['committed_units'],0)
        self.assertEqual(len(self.calls),1)
        self.assertTrue(all(isinstance(m['content'],str) for m in self.calls[0]['messages']))
        source=json.loads(self.calls[0]['messages'][1]['content'])['input']
        self.assertEqual(source['text'],cached[target])
        self.assertEqual(source['locator']['page_index'],target)
        self.assertEqual(source['locator']['part'],0)
        self.assertEqual(set(source),{'text','source_ref','locator','source_descriptors','excerpt_choices'})
        # excerpt_choices (9390b4e) are verbatim text slices of the selected unit only.
        self.assertTrue(source['excerpt_choices'])
        for choice in source['excerpt_choices']:
            self.assertIsInstance(choice,str);self.assertIn(choice,cached[target])
        self.assertEqual(len(source['source_descriptors']),1)
        self.assertEqual(source['source_descriptors'][0]['revision'],source_hash)
        serialized=json.dumps(self.calls[0])
        for field in ('content_b64','image_url','data:application/pdf'):self.assertNotIn(field,serialized)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],1)
        self.assertEqual(result['data']['progress']['read_units'],[units[target]['unit_ref']])

    def test_pdf_conversion_cached_idempotent_text_only_selected_unit(self):
        self.pdf_cache_acceptance(pdf_bytes(),2,1)

    @unittest.skipUnless(os.environ.get('SCHOOL_ACCEPTANCE_PDF'), 'private official material supplied only for explicit acceptance')
    def test_official_four_page_pdf_cache_text_only_acceptance(self):
        raw=Path(os.environ['SCHOOL_ACCEPTANCE_PDF']).read_bytes()
        self.pdf_cache_acceptance(raw,4,2)

    def test_failed_pdf_conversion_registers_no_artifact_or_grant(self):
        event=dict(self.event,upload={'suffix':'.pdf','content_b64':base64.b64encode(pdf_bytes()).decode()})
        with patch('markitdown.converters.PdfConverter.convert',side_effect=RuntimeError('fixture')):
            self.assertEqual(self.call('enroll_learning_book',{},event)['status'],'failed')
        for table in ('school_artifacts','school_units','school_authorizations','school_enrollments'):
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0],0)

    def test_blank_pdf_explicitly_reports_no_ocr_and_no_enrollment(self):
        import io
        from pypdf import PdfWriter
        writer=PdfWriter();writer.add_blank_page(width=100,height=100)
        out=io.BytesIO();writer.write(out)
        event=dict(self.event,upload={'suffix':'.pdf','content_b64':base64.b64encode(out.getvalue()).decode()})
        result=self.call('enroll_learning_book',{},event)
        self.assertEqual(result['status'],'failed')
        self.assertIn('不支持 OCR',result['error'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_enrollments').fetchone()[0],0)

    def test_auth_binding_tamper_expiry_and_scope(self):
        args={'enrollment_id':'e'}
        credential=self.signer.issue(self.event,'get_learning_progress',args)
        for name, values in [('get_learning_progress',{'enrollment_id':'other'}), ('skills_release',args),
                             ('get_learning_progress',dict(args,scope='frugal'))]:
            self.assertEqual(asyncio.run(self.broker.call(name, values, credential))['status'],'failed')
        for field in ('sender','chat','profile'):
            bad=dict(self.event); bad[field]='other'
            with self.assertRaises(ValueError): self.signer.issue(bad,'get_learning_progress',args)
        clock=[100]
        signer=self.auth.TurnSigner(self.key,owner='owner',chat='chat',clock=lambda:clock[0])
        verifier=self.auth.TurnVerifier(self.key,owner='owner',chat='chat',clock=lambda:clock[0])
        cred=signer.issue(self.event,'get_learning_progress',args)
        clock[0]=401
        with self.assertRaises(ValueError): verifier.verify(cred,'get_learning_progress',args)
        changed=copy.deepcopy(credential); changed['claims']['event']['text']='other'
        with self.assertRaises(ValueError): self.verifier.verify(changed,'get_learning_progress',args)

    def test_plain_upload_and_missing_runner_do_not_enroll_or_claim(self):
        event=dict(self.event,text='hello')
        self.assertEqual(self.call('enroll_learning_book',{},event)['status'],'failed')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_enrollments').fetchone()[0],0)
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.broker.provider_env={}
        result=self.call('study_book',{'enrollment_id':eid})
        self.assertEqual(result['status'],'unknown')
        self.assertEqual(self.store.conn.execute('SELECT sum(attempts) FROM jobs').fetchone()[0],0)

    def test_cancel_inflight_usage_remains_and_no_record(self):
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        async def transport(*args):
            self.broker.cancel()
            return HTTPResponse(200, {'choices':[{'finish_reason':'stop','message':{'content':'{}'}}]})
        self.broker.transport=transport
        result=self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        self.assertEqual(result['status'],'unknown',result)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM school_records').fetchone()[0],0)

    def test_mcp_validates_before_forwarding_and_never_exposes_auth_schema(self):
        from adapters.secretary_school.mcp_server import TOOLS
        bridge=self.runtime.AuthenticatedBridge(self.verifier, self.broker)
        args={'query':'meeting'}
        self.assertEqual(asyncio.run(bridge.call_tool('query_learned_material',args))['status'],'failed')
        signed=dict(args,_school_turn=self.signer.issue(self.event,'query_learned_material',args))
        self.assertEqual(asyncio.run(bridge.call_tool('query_learned_material',signed))['status'],'ok')
        self.assertNotIn('_school_turn',str(TOOLS))


class LayoutTests(unittest.TestCase):
    @requires_hermes
    def test_native_register_owner_chat_and_current_message_upload(self):
        import importlib.util
        path=REPO/'deploy/hermes/plugins/school_ingress/__init__.py'
        spec=importlib.util.spec_from_file_location('school_native_test',path)
        plugin=importlib.util.module_from_spec(spec)
        import sys
        sys.modules[spec.name]=plugin;spec.loader.exec_module(plugin)
        self.assertTrue(hasattr(plugin,'register'), 'native register missing')
        hooks={}
        plugin.register(SimpleNamespace(register_hook=lambda n,h:hooks.update({n:h})))
        self.assertEqual(set(hooks),{'pre_gateway_dispatch','pre_command','pre_llm_call','pre_tool_call'})
        binding={'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat'}
        source=bound_source(user_id='other',chat_id='chat',profile='school',platform=SimpleNamespace(value='feishu'))
        event=SimpleNamespace(source=source,message_id='m',text='hello',media_urls=[],internal=False)
        with patch.object(plugin,'binding',return_value=binding):
            self.assertEqual(hooks['pre_gateway_dispatch'](event=event)['action'],'skip')
            source.user_id='owner'
            self.assertIsNone(hooks['pre_gateway_dispatch'](event=event))
            identity=dict(sender='owner',chat='chat',profile='secretary-school',event_id='m')
            auth=importlib.import_module('adapters.secretary_school.turn_auth')
            with patch.object(plugin,'session_identity',return_value=identity), patch.object(plugin,'signer',return_value=auth.TurnSigner(b'a'*32,owner='owner',chat='chat')):
                gate=hooks['pre_tool_call'](tool_name='query_learned_material',args={'query':'x'})
                self.assertEqual(gate['action'],'modify')
                self.assertIn('_school_turn',gate['args'])
                identity['event_id']='unregistered'
                self.assertEqual(hooks['pre_tool_call'](tool_name='query_learned_material',args={'query':'x'})['action'],'block')

    def test_school_persona_build_without_changing_other_profiles(self):
        import importlib.util
        path=REPO/'deploy/hermes/persona/build.py'
        spec=importlib.util.spec_from_file_location('school_persona_build',path)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        profiles=json.loads((path.parent/'profiles.json').read_text())
        self.assertIn('school',profiles['profiles'])
        with tempfile.TemporaryDirectory() as temp:
            module.build(path.parent,['school'],Path(temp))
            bundle=json.loads((Path(temp)/'school/bundle.json').read_text())
            self.assertEqual(bundle['overlay']['mode_id'],'school')
            self.assertEqual(bundle['card']['data']['name'],json.loads((path.parent/'card.json').read_text())['data']['name'])

    def test_service_templates_broker_only_acl(self):
        gateway=REPO/'deploy/systemd/assisthub-school.service'
        core=REPO/'deploy/systemd/assisthub-school-core.service'
        self.assertTrue(gateway.is_file(),'school identity unit missing')
        self.assertTrue(core.is_file(),'single Core wrapper unit missing')
        text=gateway.read_text()
        for line in ('User=assisthub-school','NoNewPrivileges=true','UMask=0077','InaccessiblePaths=', 'school-broker.sock'):
            self.assertIn(line,text)
        self.assertNotIn('SupplementaryGroups=assisthub-core',text)
        self.assertIn('EnvironmentFile=/etc/assisthub-core/school-lark.env',text)
        self.assertIn('-/etc/assisthub-core',text)

if __name__=='__main__': unittest.main()

@requires_hermes
class NativeSessionTests(unittest.TestCase):
    def test_real_hermes_session_uses_school_profile_and_rejects_ambient(self):
        import importlib.util, sys
        hermes=Path(os.environ['HERMES_SOURCE_ROOT'])
        sys.path.insert(0,str(hermes)); self.addCleanup(lambda:sys.path.remove(str(hermes)))
        from gateway import session_context
        spec=importlib.util.spec_from_file_location('school_native_actual',REPO/'deploy/hermes/plugins/school_ingress/__init__.py')
        plugin=importlib.util.module_from_spec(spec);sys.modules[spec.name]=plugin;spec.loader.exec_module(plugin)
        tokens=session_context.set_session_vars(platform='feishu',chat_id='chat',user_id='owner',message_id='m',profile='school')
        try:
            self.assertEqual(plugin.session_identity(),dict(sender='owner',chat='chat',profile='secretary-school',event_id='m'))
        finally: session_context.clear_session_vars(tokens)
        session_context.reset_session_vars()
        with patch.dict(os.environ,HERMES_SESSION_PROFILE='school',HERMES_SESSION_PLATFORM='feishu',HERMES_SESSION_USER_ID='owner'):
            with self.assertRaises(ValueError): plugin.session_identity()

    def test_actual_secret_scope_and_mcp_helper_prefix(self):
        import importlib.util, sys
        source=Path(os.environ['HERMES_SOURCE_ROOT']);sys.path.insert(0,str(source));self.addCleanup(lambda:sys.path.remove(str(source)))
        from gateway import session_context
        from agent import secret_scope
        from tools.mcp_tool_schema import mcp_prefixed_tool_name
        spec=importlib.util.spec_from_file_location('school_native_prefix',REPO/'deploy/hermes/plugins/school_ingress/__init__.py')
        plugin=importlib.util.module_from_spec(spec);sys.modules[spec.name]=plugin;spec.loader.exec_module(plugin)
        with patch.dict(os.environ,{'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat'}):
            self.assertEqual(plugin.binding()['SCHOOL_OWNER_ID'],'owner')
        config={'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat'}
        event=SimpleNamespace(source=bound_source(user_id='owner',chat_id='chat',profile='school',platform=SimpleNamespace(value='feishu')),
            message_id='m',text='hello',media_urls=[],internal=False)
        tokens=session_context.set_session_vars(platform='feishu',chat_id='chat',user_id='owner',message_id='m',profile='school')
        try:
            from adapters.secretary_school.turn_auth import TurnSigner
            with patch.object(plugin,'binding',return_value=config),patch.object(plugin,'signer',return_value=TurnSigner(b'a'*32,owner='owner',chat='chat')):
                self.assertIsNone(plugin.pre_gateway_dispatch(event=event))
                name=mcp_prefixed_tool_name('secretary-school','query_learned_material')
                self.assertEqual(plugin.pre_tool_call(tool_name=name,args={'query':'x'})['action'],'modify')
                wrong=mcp_prefixed_tool_name('other-server','query_learned_material')
                self.assertEqual(plugin.pre_tool_call(tool_name=wrong,args={'query':'x'})['action'],'block')
        finally:session_context.clear_session_vars(tokens)

class AuthenticatedTransportTests(unittest.TestCase):
    setUp=RuntimeTests.setUp
    def test_transport_failure_after_authentication_is_unknown(self):
        class Unavailable:
            async def call(self, *args):raise OSError('private-socket-location')
        bridge=self.runtime.AuthenticatedBridge(self.verifier,Unavailable())
        args={'query':'meeting'}
        result=asyncio.run(bridge.call_tool('query_learned_material',dict(args,
            _school_turn=self.signer.issue(self.event,'query_learned_material',args))))
        self.assertEqual(result['status'],'unknown')
        self.assertNotIn('private-socket',str(result))

class AdmissionOrderingTests(unittest.TestCase):
    @requires_hermes
    def test_release_command_is_deferred_until_authenticated_llm_hook(self):
        import importlib.util,sys
        spec=importlib.util.spec_from_file_location('school_native_admission',REPO/'deploy/hermes/plugins/school_ingress/__init__.py')
        plugin=importlib.util.module_from_spec(spec);sys.modules[spec.name]=plugin;spec.loader.exec_module(plugin)
        event=SimpleNamespace(source=bound_source(user_id='owner',chat_id='chat',profile='school',platform=SimpleNamespace(value='feishu')),
            message_id='m',text='准备发布技能：meeting-brief 1 mimi-secretary',media_urls=[],internal=False)
        config={'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat','SCHOOL_BROKER_SOCKET':'synthetic'}
        from adapters.secretary_school.turn_auth import TurnSigner
        with patch.object(plugin,'binding',return_value=config),patch.object(plugin,'signer',return_value=TurnSigner(b'a'*32,owner='owner',chat='chat')), \
             patch('adapters.secretary_school.broker.BrokerClient') as client:
            client.return_value.call_sync.return_value={'status':'ok','data':{'body_hash':'fixture'}}
            self.assertIsNone(plugin.pre_gateway_dispatch(event=event))
            client.return_value.call_sync.assert_not_called()
            identity=dict(sender='owner',chat='chat',profile='secretary-school',event_id='m')
            with patch.object(plugin,'session_identity',return_value=identity):
                result=plugin.pre_llm_call()
                self.assertIn('fixture',result['context'])
                self.assertEqual(client.return_value.call_sync.call_count,1)
                plugin.pre_llm_call()
                self.assertEqual(client.return_value.call_sync.call_count,1)

    @requires_hermes
    def test_duplicate_dispatch_and_lost_response_never_retry(self):
        import importlib.util,sys
        spec=importlib.util.spec_from_file_location('school_admission_retry',REPO/'deploy/hermes/plugins/school_ingress/__init__.py')
        plugin=importlib.util.module_from_spec(spec);sys.modules[spec.name]=plugin;spec.loader.exec_module(plugin)
        event=SimpleNamespace(source=bound_source(user_id='owner',chat_id='chat',profile='school',platform=SimpleNamespace(value='feishu')),
            message_id='m',text='准备发布技能：meeting-brief 1 mimi-secretary',media_urls=[],internal=False)
        config={'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat','SCHOOL_BROKER_SOCKET':'synthetic'}
        identity=dict(sender='owner',chat='chat',profile='secretary-school',event_id='m')
        from adapters.secretary_school.turn_auth import TurnSigner
        with patch.object(plugin,'binding',return_value=config),patch.object(plugin,'signer',return_value=TurnSigner(b'a'*32,owner='owner',chat='chat')), \
             patch('adapters.secretary_school.broker.BrokerClient') as client:
            client.return_value.call_sync.side_effect=OSError('private-diagnostic')
            plugin.pre_gateway_dispatch(event=event)
            with patch.object(plugin,'session_identity',side_effect=ValueError('not admitted')):
                plugin.pre_llm_call();client.return_value.call_sync.assert_not_called()
            with patch.object(plugin,'session_identity',return_value=identity):
                self.assertIn('unknown',plugin.pre_llm_call()['context'])
                plugin.pre_gateway_dispatch(event=event)
                self.assertNotIn('private-diagnostic',plugin.pre_llm_call()['context'])
                self.assertEqual(client.return_value.call_sync.call_count,1)
                event.text='确认发布：different sha256:'+'f'*64
                self.assertEqual(plugin.pre_gateway_dispatch(event=event)['action'],'skip')


class StudentGrammarTests(unittest.TestCase):
    def test_literal_normal_and_retained_slash_all_seven(self):
        from adapters.secretary_school.school_commands import parse_command
        forms=[('deadline school task','submit_student_deadline',{'school_selector':'school','task_id':'task'}),
            ('case read admin case','read_admin_case',{'admin_selector':'admin','case_id':'case'}),
            ('case create admin {"kind":"visa","subject":"Visa"}','create_admin_case',
                {'admin_selector':'admin','kind':'visa','subject':'Visa'})]
        for operation in ('set_admin_phase','request_admin_supplement','decide_admin_case','close_admin_case'):
            forms.append(('admin '+operation+' admin {"case_id":"case"}',operation,
                          {'admin_selector':'admin','case_id':'case'}))
        for suffix,name,args in forms:
            for prefix in ('student ','/student '):
                with self.subTest(text=prefix+suffix):self.assertEqual(parse_command(prefix+suffix),(name,args))

    def test_prefix_separator_json_and_unknown_refusals(self):
        from adapters.secretary_school.school_commands import parse_command
        for text in ('Student deadline school task',' student deadline school task','student\tdeadline school task',
            'student  deadline school task','student deadline school task\nstudent deadline school other',
            'student deadline school task\n','student case create admin {"kind":"v","subject":"a","subject":"b"}',
            'student case create admin {"kind":"v","subject":"a","owner_ref":"forged"}',
            'student admin execute admin {}','student admin close_admin_case admin {"scope":"forged"}',
            'student case read admin','student case read admin case extra','student case create admin NaN'):
            with self.subTest(text=text):self.assertIsNone(parse_command(text))
