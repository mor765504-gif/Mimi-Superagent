"""Execute actual native methods/hooks in an isolated copy of offline c075.

Support policy/session/PluginManager/presentation leaves are synthetic. No git,
live Hermes, credentials, providers or sends; no invented native selection port.
"""
import ast
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from adapters.secretary_school.turn_auth import TurnVerifier
from assisthub_core.server import CoreServer
from assisthub_core.store import open_reader

REPO=Path(__file__).resolve().parents[5]
PIN=Path('/private/tmp/assisthub-state-20261007/U-admission-pin-c075')


class NativeIngressTests(unittest.TestCase):
    def setUp(self):
        spec=importlib.util.spec_from_file_location('native_ingress_support',
            REPO/'deploy/hermes/test_patch_hermes_student_identity.py')
        support=importlib.util.module_from_spec(spec);sys.modules[spec.name]=support;spec.loader.exec_module(support)
        self.addCleanup(lambda:sys.modules.pop(spec.name,None))
        # Use the existing offline pin, never support.prepare_pin's Git fallback.
        support.PIN=PIN;support.STATE=Path('/private/tmp/vnext18-native-hermes-ingress-20261020')
        self.support=support
        f=support.StudentNativeIdentityTests(methodName='runTest');self.f=f
        self.addCleanup(f.doCleanups)
        def actual_core(*args,**kwargs):
            return CoreServer(*args,**kwargs,material_turn_verifier=TurnVerifier(b'k'*32,owner='owner',chat='chat'))
        with patch.object(f,'prepare_pin',return_value=None),patch('assisthub_core.server.CoreServer',actual_core):
            f.setUp()
        f.broker.material_host_socket=f.root/'h.sock'
        patcher=support.load(REPO/'deploy/hermes/patch_hermes_material_authority.py','native_ingress_patcher')
        self.patcher=patcher
        patcher.install(f.native_root);patcher.install(f.native_root,check=True)
        path=f.native_root/'gateway/run_inbound.py';source=path.read_text()
        cls=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name=='GatewayInboundMixin')
        nodes=[n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and
            (n.name=='_handle_message' or n.name.startswith(('_hm_material','_hm_native_selection','_hm_student','_student_','_run_student')))]
        namespace=dict(f.runner._handle_message.__func__.__globals__)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__',
            names=[ast.alias(name='annotations')],level=0)]+nodes,type_ignores=[])),str(path),'exec'),namespace)
        for node in nodes:setattr(type(f.runner),node.name,namespace[node.name])
        f.runner._run_post_turn_hooks=lambda **kwargs:asyncio.sleep(0)
        # Actual existing approval lifecycle, replacing the old inert support leaf.
        import shutil
        slash_path=f.native_root/'tools/slash_confirm.py'
        slash_path.parent.mkdir(exist_ok=True)
        shutil.copyfile('/Users/run176504/.control-plane/refs/hermes-agent-hk-20261017/tools/slash_confirm.py',slash_path)
        slash=support.load(slash_path,'tools.slash_confirm')
        sys.modules['tools'].slash_confirm=slash
        ctl=patch.object(f.plugin,'_material_projection',return_value={'owner':'owner','chat':'chat'})
        ctl.start();self.addCleanup(ctl.stop)

    def dispatch(self,event):return asyncio.run(self.f.runner._handle_message(event))

    def test_native_import_exact_gap_no_model_metadata_stored_receipt_or_attachment_promotion(self):
        f=self.f
        for index,kind in enumerate(('manual','document')):
            event=f.event('no-selection-'+str(index),'student input '+kind+' '+kind+' model-selector')
            event.metadata={'selected_source':{'selector':'model-selector'},'processing_approval':True}
            event.raw_message={'selection':'old-receipt'};event.reply_to_text='previous selected material'
            self.assertIn('needs_authorization',self.dispatch(event))
            key=('owner','chat','secretary-school',event.message_id)
            self.assertEqual(f.plugin._events[key][1]['student_capability_gap'],
                'native_current_selected_source_unavailable')
            self.assertNotIn(key,f.plugin._results)
            self.assertIn('needs_authorization',self.dispatch(event))
        attached=f.event('attached-is-no-selection','student input document document path-selector',
            media_urls=['/unread/native.pdf'],media_types=['document'])
        self.assertIn('needs_authorization',self.dispatch(attached))
        self.assertEqual(f.effects,[]);self.assertFalse(f.plugin._material_tasks)
        with open_reader(f.core.store.db_path) as db:
            for table in ('source_events','receipts','cases'):
                self.assertEqual(db.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
        self.assertEqual(Path(f.runner._handle_message.__func__.__code__.co_filename),
            f.native_root/'gateway/run_inbound.py')

    def test_actual_native_hook_broker_school_consumer_persistent_readback(self):
        f=self.f
        result=self.dispatch(f.event('actual-school'))
        self.assertIn('completed',result)
        self.assertEqual(len(f.effects),1)
        with open_reader(f.core.store.db_path) as db:
            cases=[dict(r) for r in db.execute('SELECT * FROM cases')]
        self.assertEqual(len(cases),1);self.assertEqual(cases[0]['subject'],'Visa')
        self.assertEqual(f.agent_calls,[])

    def test_native_lost_broker_reply_after_actual_school_write_unknown_no_replay(self):
        f=self.f;actual=f.broker.call
        async def lost(name,args,credential):
            await actual(name,args,credential)  # Actual Core/School write, no fake receipt.
            raise ConnectionError('synthetic broker reply loss after actual commit')
        f.broker.call=lost
        event=f.event('lost-reply')
        self.assertIn('unknown',self.dispatch(event))
        self.assertIn('unknown',self.dispatch(event))
        self.assertEqual(len(f.effects),1)
        with open_reader(f.core.store.db_path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cases').fetchone()[0],1)
        outcome=f.plugin._results[('owner','chat','secretary-school','lost-reply')]
        self.assertEqual(outcome.state,'unknown');self.assertIsNone(outcome.receipt)

    def test_wrong_profile_and_unauthorized_admission_no_effect(self):
        f=self.f;event=f.event('private','student input manual manual selector',profile='private')
        self.dispatch(event)
        self.assertFalse(f.effects);self.assertFalse(f.plugin._material_tasks)
        f.runner.authorized=False
        self.assertIsNone(self.dispatch(f.event('not-admitted','student input document document selector')))
        self.assertFalse(f.effects)

    def test_native_source_held_request_eof_and_admitted_stop(self):
        from adapters.multimodal.production import MaterialRegistry,MaterialReadGuard
        from adapters.secretary_school.runtime import SchoolBroker
        f=self.f
        # The Student support trace expects a Student outer credential. Material
        # read has an empty outer credential; execute the actual broker directly.
        f.broker.call=SchoolBroker.call.__get__(f.broker)
        root=f.root/'materials';root.mkdir(mode=0o700)
        registry=MaterialRegistry(root,'owner',canonical_reads=True)
        upload=f.root/'native.png';upload.write_bytes(b'\x89PNG\r\n\x1a\nsynthetic')
        event=f.event('source-life','Read this current attachment',media_urls=[str(upload)],media_types=['image'])
        async def consume(event,*args):
            tokens=f.runner._set_session_env(self.support.SimpleNamespace(source=event.source,session_key='session:chat'))
            try:
                refs=f.plugin._current_event()['materials']
                decision=f.plugin.pre_tool_call('mcp__multimodal__inspect_media',{'material_ref':refs[0]})
                self.assertEqual(decision['action'],'modify',decision)
                self.old=decision['args'];self.lease=next(iter(f.plugin._material_tasks.values()))
                guard=MaterialReadGuard(f.root/'s.sock',self.old['_material_turn'],tool='inspect_media',
                    arguments={'material_ref':refs[0]},owner='owner',chat='chat')
                from adapters.capability_contracts import MaterialRef
                ref=MaterialRef.from_dict(refs[0]);guard.check(ref)
                if self.stop:
                    self.assertEqual(await f.runner._handle_message(f.event('stop-now','/stop')),'native-stop')
                    with self.assertRaises(PermissionError):guard.check(ref)
                    with self.assertRaises(PermissionError):guard.release()
                else:
                    guard.release()
                return 'read-checked'
            finally:f.runner._clear_session_env(tokens)
        f.runner._handle_message_with_agent=consume
        with patch.object(f.plugin,'_material_registry',return_value=registry),\
                patch.object(f.plugin,'_multimodal_outbound_active',return_value=False):
            for self.stop in (False,True):
                event.message_id='source-stop' if self.stop else 'source-life'
                event.source.message_id=event.message_id
                self.assertEqual(self.dispatch(event),'read-checked')
                self.assertFalse(f.plugin._material_tasks);self.assertIsNone(self.lease.source.connection)
                with self.assertRaises(PermissionError):
                    MaterialReadGuard(f.root/'s.sock',self.old['_material_turn'],tool='inspect_media',
                        arguments={'material_ref':self.old['material_ref']},owner='owner',chat='chat')

    def test_exact_pinned_patch_composition_idempotence_and_drift_refusal(self):
        import hashlib
        f=self.f;path=f.native_root/'gateway/run_inbound.py';source=path.read_text()
        self.assertEqual(self.patcher.patched_source(source),source)
        self.assertEqual(f.patcher.patched_source('gateway/run_inbound.py',source),source)
        stop=self.support.load(REPO/'deploy/hermes/patch_hermes_school_stop.py','native_ingress_stop')
        composed=stop.patched_source(source)
        self.assertEqual(self.patcher.patched_source(composed),composed)
        self.assertEqual(hashlib.sha256(Path(f.plugin.__file__).read_bytes()).hexdigest(),self.patcher.SCHOOL_HASH)
        print('ISOLATED_NATIVE_ORIGIN',path)
        print('ISOLATED_NATIVE_SHA256',hashlib.sha256(source.encode()).hexdigest())
        print('NATIVE_EVENT_ORIGIN',self.support.PIN/'gateway/platforms/event.py')
        print('LOADED_PLUGIN_ORIGIN',f.plugin.__file__)
        print('PINNED_NATIVE_SOURCE',f.patcher.PIN)
        with self.assertRaises(ValueError):self.patcher.patched_source(source+'\n# drift\n')
