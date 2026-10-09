"""Pinned native admission/loaded plugin -> real Core/broker -> MM subprocess.

Native policy/agent presentation leaves are synthetic; admission, patch, signer,
Core authority, kernel IPC, registry and MM consumer are actual code.
"""
import asyncio
import ast
import importlib.util
import json
import os
import signal
import subprocess
import time
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

from adapters.secretary_school.tests import test_material_authority as mm_tests
BUILD=mm_tests.BUILD

REPO=Path(__file__).resolve().parents[5]


class NativeMaterialTests(unittest.TestCase):
    def setUp(self):
        installer=REPO/'deploy/hermes/patch_hermes_material_authority.py'
        self.assertTrue(installer.is_file(),'missing actual post-admission native task lifecycle')
        BUILD.mkdir(parents=True,exist_ok=True)
        spec=importlib.util.spec_from_file_location('material_native_support',REPO/'deploy/hermes/test_patch_hermes_student_identity.py')
        support=importlib.util.module_from_spec(spec);sys.modules[spec.name]=support;spec.loader.exec_module(support)
        support.STATE=BUILD
        self.support=support
        self.fixture=support.StudentNativeIdentityTests(methodName='runTest')
        from assisthub_core.server import CoreServer
        from adapters.secretary_school.turn_auth import TurnVerifier
        def actual_core(*args,**kwargs):
            return CoreServer(*args,**kwargs,material_turn_verifier=TurnVerifier(b'k'*32,owner='owner',chat='chat'))
        with patch('assisthub_core.server.CoreServer',actual_core):self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f=self.fixture
        from adapters.secretary_school.runtime import SchoolBroker
        f.broker.material_host_socket=f.root/'h.sock'
        f.broker.call=SchoolBroker.call.__get__(f.broker)
        self.mm=mm_tests.BrokerMMTests(methodName='runTest');self.mm.setUp();self.addCleanup(self.mm.doCleanups)
        self.mm.event=dict(sender='owner',chat='chat',profile='secretary-school',event_id='request-1',text='Read this attached image locally')
        self.mm.signer=f.signer
        self.mm.config=self.mm.root/'host.json'
        self.mm.config.write_text(json.dumps(dict(owner='owner',chat='chat',blob_root=str(self.mm.blobs),
            free_quota_only_confirmed=False,material_authority_required=True,material_authority_broker=str(f.root/'s.sock'))))
        self.mm.config.chmod(0o640)
        config=ModuleType('hermes_cli.config')
        config.load_config_readonly=lambda:dict(mcp_servers={'multimodal':{'env':{'ASSISTHUB_MULTIMODAL_HOST':str(self.mm.config)}}})
        configpatch=patch.dict(sys.modules,{'hermes_cli.config':config});configpatch.start();self.addCleanup(configpatch.stop)
        patcher=support.load(installer,'material_native_patcher')
        patcher.install(f.native_root)
        patcher.install(f.native_root,check=True)
        self.patcher=patcher
        source=(f.native_root/'gateway/run_inbound.py').read_text()
        # Compile exact installed methods including material helpers, preserving code origins.
        original=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name=='GatewayInboundMixin')
        nodes=[n for n in original.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and
               (n.name=='_handle_message' or n.name.startswith('_hm_material'))]
        namespace=dict(f.runner._handle_message.__func__.__globals__)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0)]+nodes,type_ignores=[])),
            str(f.native_root/'gateway/run_inbound.py'),'exec'),namespace)
        for node in nodes:setattr(type(f.runner),node.name,namespace[node.name])
        f.runner._run_post_turn_hooks=lambda **kwargs:asyncio.sleep(0)
        self.upload=self.mm.root/'own.png';self.upload.write_bytes(b'\x89PNG\r\n\x1a\nself-authored native test')
        self.event=f.event('request-1','Read this attached image locally',media_urls=[str(self.upload)],media_types=['image'])

    def dispatch(self,tool='inspect_media'):
        f=self.fixture
        async def actual_mm(event,*args):
            tokens=f.runner._set_session_env(self.support.SimpleNamespace(source=event.source,session_key='session:chat'))
            try:
                refs=f.plugin._current_event()['materials']
                self.mm.ref=__import__('adapters.capability_contracts',fromlist=['MaterialRef']).MaterialRef.from_dict(refs[0])
                results=[]
                for _ in range(2):
                    decision=f.plugin.pre_tool_call('mcp__multimodal__'+tool,{'material_ref':refs[0]})
                    self.assertEqual(decision['action'],'modify',decision)
                    results.append(await asyncio.to_thread(self.mm.stdio,decision['args'],tool=tool))
                self.old=self.tool_decision(tool)['args']
                return results
            finally:f.runner._clear_session_env(tokens)
        f.runner._handle_message_with_agent=actual_mm
        return asyncio.run(f.runner._handle_message(self.event))

    def test_actual_native_admission_to_stdio_and_close(self):
        results=self.dispatch()
        self.assertEqual([r['status'] for r in results],['ok','ok'])
        self.assertIsNone(self.mm.stdio(self.old)['data'])
        self.assertEqual(Path(self.fixture.runner._handle_message.__func__.__code__.co_filename),
                         self.fixture.native_root/'gateway/run_inbound.py')

    def tool_decision(self,tool='inspect_media'):
        f=self.fixture
        refs=f.plugin._current_event()['materials']
        return f.plugin.pre_tool_call('mcp__multimodal__'+tool,{'material_ref':refs[0]})

    def test_native_canonical_link_read_supplies_actual_stdio_inspect_and_parse_bytes(self):
        marker=self.mm.root/'canonical-read.jsonl'
        harness=self.mm.root/'canonical_stdio.py'
        harness.write_text(CANONICAL_MM.replace('TRACE_PATH',repr(str(marker))))
        self.mm.stdio_runner=harness
        self.assertEqual([r['status'] for r in self.dispatch()],['ok','ok'])
        self.assertIsNone(self.mm.stdio(self.old)['data'])
        f=self.fixture
        self.event=f.event('parse-request','Read this attached image locally',media_urls=[str(self.upload)],media_types=['image'])
        parsed=self.dispatch('parse_document')
        self.assertEqual([r['capability_outcome'] for r in parsed],['partial','partial'],parsed)
        self.assertEqual(parsed[0]['data']['capability_result']['data']['parser'],'no_ocr')
        traces=[json.loads(line) for line in marker.read_text().splitlines()]
        self.assertEqual(len(traces),4)
        self.assertEqual([t['consumer'] for t in traces],['inspect','inspect','parse','parse'])
        for trace in traces:
            self.assertTrue(trace['opaque'].startswith('mm-original:'))
            self.assertEqual(trace['read_origin'],str(REPO/'adapters/link_intake/service.py'))
            self.assertEqual(trace['reader_origin'],str(REPO/'adapters/multimodal/intake.py'))

    def test_native_denied_and_control_disabled_never_issue(self):
        f=self.fixture
        f.runner.authorized=False
        self.assertIsNone(asyncio.run(f.runner._handle_message(self.event)))
        self.assertFalse(f.plugin._material_tasks)
        f.runner.authorized=True;self.event.allow_gateway_control=False
        async def denied(event,*args):
            tokens=f.runner._set_session_env(self.support.SimpleNamespace(source=event.source,session_key='session:chat'))
            try:return self.tool_decision()
            finally:f.runner._clear_session_env(tokens)
        f.runner._handle_message_with_agent=denied
        self.assertEqual(asyncio.run(f.runner._handle_message(self.event))['action'],'block')
        self.assertFalse(f.plugin._material_tasks)

    def test_native_stop_during_actual_stdio_read_suppresses_release(self):
        f=self.fixture
        ready=self.mm.root/'ready';resume=self.mm.root/'resume'
        harness=self.mm.root/'pause_mm_read.py'
        harness.write_text(PAUSE_MM)
        async def reading(event,*args):
            tokens=f.runner._set_session_env(self.support.SimpleNamespace(source=event.source,session_key='session:chat'))
            process=None
            try:
                decision=self.tool_decision();self.assertEqual(decision['action'],'modify',decision)
                env=dict(os.environ,PYTHONPATH=str(REPO)+os.pathsep+str(REPO/'core'),PYTHONDONTWRITEBYTECODE='1',
                    ASSISTHUB_CAPABILITY_HOST_FACTORY='adapters.multimodal.production:load_host_context',
                    ASSISTHUB_MULTIMODAL_HOST=str(self.mm.config),MATERIAL_READY=str(ready),MATERIAL_RESUME=str(resume))
                process=await asyncio.create_subprocess_exec(sys.executable,'-B',str(harness),
                    stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,env=env,cwd=REPO)
                req=dict(jsonrpc='2.0',id='read',method='tools/call',params=dict(name='inspect_media',arguments=decision['args']))
                process.stdin.write((json.dumps(req)+'\n').encode());await process.stdin.drain()
                deadline=time.monotonic()+10
                while not ready.exists():
                    if process.returncode is not None or time.monotonic()>deadline:self.fail('actual read barrier never reached')
                    await asyncio.sleep(.01)
                # Actual admitted native /stop must synchronously revoke before returning its normal reply.
                self.assertEqual(await f.runner._handle_message(f.event('stop-actual','/stop')),'native-stop')
                self.assertFalse(f.plugin._material_tasks)
                resume.touch();out,err=await asyncio.wait_for(process.communicate(),10)
                self.assertEqual(process.returncode,0,err.decode())
                result=json.loads(json.loads(out)['result']['content'][0]['text'])
                self.assertEqual(result['capability_outcome'],'needs_authorization',result)
                self.assertIsNone(result['data'])
                return result
            finally:
                resume.touch()
                if process is not None and process.returncode is None:
                    process.kill();await process.wait()
                f.runner._clear_session_env(tokens)
        f.runner._handle_message_with_agent=reading
        asyncio.run(f.runner._handle_message(self.event))

    @unittest.skipUnless(hasattr(os,'fork'),'Unix gateway socket lifecycle')
    def test_actual_native_gateway_process_exit_old_denied_fresh_request_positive(self):
        f=self.fixture;ready=self.mm.root/'gateway-ready.json'
        async def holding(event,*args):
            tokens=f.runner._set_session_env(self.support.SimpleNamespace(source=event.source,session_key='session:chat'))
            try:
                decision=self.tool_decision()
                if decision['action']!='modify':raise AssertionError(decision)
                ready.write_text(json.dumps(dict(live=decision['args'],old=self.tool_decision()['args'])))
                await asyncio.Event().wait()
            finally:f.runner._clear_session_env(tokens)
        f.runner._handle_message_with_agent=holding
        child=os.fork()
        if child==0:
            try:asyncio.run(f.runner._handle_message(self.event))
            except BaseException:
                import traceback
                (self.mm.root/'gateway-error').write_text(traceback.format_exc());os._exit(2)
            os._exit(0)
        try:
            deadline=time.monotonic()+10
            while not ready.exists():
                if time.monotonic()>deadline:self.fail('actual child native handler did not admit')
                time.sleep(.01)
            packets=json.loads(ready.read_text());old=packets['old']
            # Fresh signed invocations from the child task prove actual MM restart consults live Core.
            self.assertEqual(self.mm.stdio(packets['live'])['status'],'ok')
            os.kill(child,signal.SIGTERM);_,status=os.waitpid(child,0);child=None
            self.assertTrue(os.WIFSIGNALED(status))
            deadline=time.monotonic()+2
            while True:
                result=self.mm.stdio(old)
                if result['status']!='ok':break
                if time.monotonic()>deadline:self.fail('gateway process EOF did not revoke')
            self.assertIsNone(result['data'])
        finally:
            if child is not None:os.kill(child,signal.SIGTERM);os.waitpid(child,0)
        self.event=f.event('request-new','Read this attached image locally',media_urls=[str(self.upload)],media_types=['image'])
        self.assertEqual([r['status'] for r in self.dispatch()],['ok','ok'])

    def test_actual_core_restart_same_original_old_envelope_denied_new_native_request_positive(self):
        f=self.fixture
        async def restarting(event,*args):
            tokens=f.runner._set_session_env(self.support.SimpleNamespace(source=event.source,session_key='session:chat'))
            try:
                live=self.tool_decision()['args'];old=self.tool_decision()['args']
                result=await asyncio.to_thread(self.mm.stdio,live)
                self.assertEqual(result['status'],'ok',result)
                self.old_sha=live['material_ref']['sha256'];self.old_epoch=live['_material_turn']['payload']['binding']['epoch']
                await asyncio.to_thread(f.core.stop)
                from assisthub_core.server import CoreServer
                from adapters.secretary_school.turn_auth import TurnVerifier
                restarted=CoreServer(f.root/'c.db',f.root/'b',f.root/'w.sock',host_socket_path=f.root/'h.sock',
                    material_turn_verifier=TurnVerifier(b'k'*32,owner='owner',chat='chat'))
                restarted.start();self.addCleanup(restarted.stop)
                result=await asyncio.to_thread(self.mm.stdio,old)
                self.assertEqual(result['capability_outcome'],'needs_authorization',result)
                self.assertIsNone(result['data'])
            finally:f.runner._clear_session_env(tokens)
        f.runner._handle_message_with_agent=restarting
        asyncio.run(f.runner._handle_message(self.event))
        self.event=f.event('after-core-restart','Read this attached image locally',media_urls=[str(self.upload)],media_types=['image'])
        self.assertEqual([r['status'] for r in self.dispatch()],['ok','ok'])
        self.assertEqual(self.old['material_ref']['sha256'],self.old_sha)
        self.assertNotEqual(self.old['_material_turn']['payload']['binding']['epoch'],self.old_epoch)

    def test_stop_disposes_all_native_sources_when_one_control_connection_failed(self):
        f=self.fixture
        async def first(event,*args):
            first_lease=next(iter(f.plugin._material_tasks.values()))
            async def second(second_event,*args):
                tokens=f.runner._set_session_env(self.support.SimpleNamespace(source=second_event.source,session_key='session:chat'))
                try:
                    old=self.tool_decision()['args']
                    first_lease.source.close()  # Real source EOF while original native task still unwinds.
                    self.assertEqual(await f.runner._handle_message(f.event('stop-failed-source','/stop')),'native-stop')
                    result=await asyncio.to_thread(self.mm.stdio,old)
                    self.assertIsNone(result['data'],result)
                    self.assertEqual(result['capability_outcome'],'needs_authorization',result)
                finally:f.runner._clear_session_env(tokens)
            f.runner._handle_message_with_agent=second
            await f.runner._handle_message(f.event('second-concurrent','Read this attached image locally',
                media_urls=[str(self.upload)],media_types=['image']))
        f.runner._handle_message_with_agent=first
        asyncio.run(f.runner._handle_message(self.event))

    def test_installed_native_patch_legacy_without_mm_package_preserves_student(self):
        f=self.fixture
        config=sys.modules['hermes_cli.config']
        with patch.object(config,'load_config_readonly',return_value={}), \
                patch.dict(sys.modules,{'adapters.multimodal.production':None}):
            result=asyncio.run(f.runner._handle_message(f.event('legacy-student')))
        self.assertIn('completed',result)
        self.assertFalse(f.plugin._material_tasks)

    def test_installer_student_stop_composition(self):
        f=self.fixture;path=f.native_root/'gateway/run_inbound.py';source=path.read_text()
        self.assertEqual(self.patcher.patched_source(source),source)
        self.assertEqual(f.patcher.patched_source('gateway/run_inbound.py',source),source)
        stop=self.support.load(REPO/'deploy/hermes/patch_hermes_school_stop.py','material_stop_composition')
        composed=stop.patched_source(source)
        self.assertEqual(self.patcher.patched_source(composed),composed)
        self.assertEqual(f.patcher.patched_source('gateway/run_inbound.py',composed),composed)


PAUSE_MM = """# Private test-only instrumentation of actual controlled file read, no authority replacement.
import os,time
from pathlib import Path
from contextlib import contextmanager
from adapters.multimodal import intake,mcp_server
original=intake._open_controlled
@contextmanager
def paused(path,root):
    with original(path,root) as (stream,fd,name):
        class Observed:
            once=False
            def __getattr__(self,name):return getattr(stream,name)
            def read(self,*args):
                data=stream.read(*args)
                if not self.once:
                    self.once=True;Path(os.environ['MATERIAL_READY']).touch()
                    deadline=time.monotonic()+10
                    while not Path(os.environ['MATERIAL_RESUME']).exists():
                        if time.monotonic()>deadline:raise TimeoutError('read barrier timeout')
                        time.sleep(.01)
                return data
        yield Observed(),fd,name
intake._open_controlled=paused
mcp_server.main()
"""


CANONICAL_MM = """# Observe real Link read return bytes; never replace Core authority or owner lookup.
import json
from pathlib import Path
from adapters.link_intake.service import LinkIntakeService
from adapters.multimodal import intake,documents,mcp_server
original_read=LinkIntakeService.read
original_detect=intake._detect_type
original_extract=documents._extract
class LinkBytes(bytes):pass
trace={}
def read(service,opaque,reader):
    data=original_read(service,opaque,reader)
    trace.update(opaque=opaque,read_origin=original_read.__code__.co_filename,
                 reader_origin=reader.__code__.co_filename)
    return LinkBytes(data)
def detect(data):
    if not isinstance(data,LinkBytes):raise AssertionError('business bytes bypassed Link read')
    trace['consumer']='inspect'
    return original_detect(data)
def extract(data,kind):
    if not isinstance(data,LinkBytes):raise AssertionError('parser bytes bypassed Link read')
    trace['consumer']='parse'
    return original_extract(data,kind)
LinkIntakeService.read=read
intake._detect_type=detect
documents._extract=extract
mcp_server.main()
if trace:
    with Path(TRACE_PATH).open('a') as stream:stream.write(json.dumps(trace)+'\\n')
"""
