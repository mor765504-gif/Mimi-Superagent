"""Execute extracted pinned native code, U11 bridge and real Core temporary Store.

Only the missing tool guard wait/transport and external file effect are fakes.
This proves the available native producer/consumer + U11 adapter, NOT that the
unavailable pinned tool caller has been replaced in a complete Hermes checkout.
"""
import ast
import asyncio
from contextlib import suppress
import importlib.util
import json
import logging
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
from types import SimpleNamespace, ModuleType
from typing import Any, Callable, Dict, List, Optional
import unittest
from unittest.mock import patch as mock_patch

ROOT = Path(__file__).resolve().parents[3]
LAB = ROOT.parent.parent
SOURCE = LAB.parent / 'sources/hermes-api_server_runs.py'
API_SOURCE = LAB.parent / 'sources/hermes-api_server.py'
sys.path.insert(0, str(ROOT/'core'))
from assisthub_core.store import Store
spec = importlib.util.spec_from_file_location('u11_native_patch', ROOT/'deploy/hermes/patch_hermes_approval.py')
u11 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u11)


def extracted(source, names, namespace):
    """Compile exact AST nodes from actual source, with original file/line info."""
    tree = ast.parse(source.read_text(), filename=str(source))
    selected = [n for n in tree.body if getattr(n, 'name', None) in names or
                (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in n.targets))]
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(source), 'exec'), namespace)
    return namespace


class NativeSourceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='u11-native-')
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.store.conn.executescript((ROOT/'core/assisthub_core/ui26_schema_approval.sql').read_text())
        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self.identity = dict(authenticated=True, principal='native-owner', profile='native-profile', allowed_sessions=['native-session'])
        # Apply the real patch entry to a disposable copy, not installed Hermes.
        target = self.root/'hermes/gateway/platforms/api_server_runs.py'
        target.parent.mkdir(parents=True)
        shutil.copyfile(SOURCE, target)
        self.original_source = SOURCE.read_text()
        # Historical producer-only assertions use the explicit source helper.
        # Full application now requires all native leaves (tested in a3).
        target.write_text(u11.patch_native_runs_source(target.read_text()))
        self.assertEqual(u11.patch_native_runs_source(target.read_text()), target.read_text())
        self.assertEqual(SOURCE.read_text(), self.original_source)
        # aiohttp is absent here. JSON Response is an I/O double; the route and
        # validation/state logic below are compiled unchanged from pinned source.
        web = SimpleNamespace(json_response=lambda value: SimpleNamespace(body=json.dumps(value).encode(), status=200))
        ns = dict(asyncio=asyncio, time=time, suppress=suppress, Any=Any, Dict=Dict,
                  List=List, Optional=Optional, Callable=Callable, web=web,
                  logger=logging.getLogger('u11-native-test'), _RunLaunch=SimpleNamespace, TERMINAL_STATUSES={'completed','cancelled','failed','interrupted'},
                  _json_error=lambda fmt,message,code=None,status=400: SimpleNamespace(body=json.dumps({'error':message,'code':code}).encode(),status=status),
                  _run_not_found=lambda fmt,run_id: SimpleNamespace(body=b'{}',status=404))
        self.ns = extracted(target, {'_run_event','_make_approval_notify','_set_run_status','_load_owned_run',
                                    '_mark_run_event','_handle_run_approval','_APPROVAL_CHOICE_ALIASES'}, ns)
        apins = extracted(API_SOURCE, {'_approval_event_choices'}, {})
        self.api = SimpleNamespace(_approval_event_choices=apins['_approval_event_choices'],
                                   _coerce_request_bool=lambda v,default=False: default if v is None else bool(v),
                                   _openai_error=None)
        self.adapter = SimpleNamespace(_run_statuses={'native-run':{'status':'running'}}, _run_idempotency_ids=set(),
            _run_streams={'native-run':self.queue}, _active_run_agents={}, _active_run_tasks={},
            _run_approval_sessions={'native-run':'native-run'}, _room_grant_token=lambda request:False,
            _check_run_auth=lambda request,permission:None, _request_owns_run=lambda request,run:run=='native-run')
        self.adapter._durable_run_status = lambda request,run:self.adapter._run_statuses.get(run)
        self.adapter._set_run_status = lambda *args,**kwargs:ns['_set_run_status'](self.adapter,*args,**kwargs)
        self.run = SimpleNamespace(run_id='native-run',session_id='native-session',approval_session_key='native-run',queue=self.queue)
        self.native_calls = []
        self.tools = ModuleType('tools'); self.approval = ModuleType('tools.approval')
        def resolve(session_key, choice, *, resolve_all, request_id):
            self.native_calls.append(dict(session_key=session_key,choice=choice,resolve_all=resolve_all,request_id=request_id))
            return 1
        self.approval.resolve_gateway_approval = resolve
        self.modules = mock_patch.dict(sys.modules, {'tools':self.tools,'tools.approval':self.approval})
        self.modules.start()
        def approve(run_id,choice,request_id):
            async def route():
                async def body():return dict(choice=choice,request_id=request_id)
                request = SimpleNamespace(match_info={'run_id':run_id},json=body)
                response = await ns['_handle_run_approval'](self.adapter,request,_api_server=self.api)
                if response.status != 200:raise RuntimeError(response.body)
                return json.loads(response.body)
            return asyncio.run_coroutine_threadsafe(route(), self.loop).result(5)
        self.authority = u11.ApprovalAuthority(self.store,approve=approve,stop=lambda run:dict(run_id=run,status='stopping'))
        self.effects = []
        def execute(args):
            self.effects.append(dict(args)); path=self.root/args['filename'];path.write_text('native-approved-effect')
            return dict(receipt_id='native-file-receipt',status='succeeded',content=path.read_text())
        def compensate(args,receipt):
            path=self.root/args['filename'];path.unlink()
            return dict(receipt_id='native-undo-receipt',status='compensated',original_receipt_id=receipt['receipt_id'])
        self.authority.bind_action('isolated-file',execute,compensate)
        self.bridge = u11.install_native_approval_bridge(self.adapter,self.authority)
        self.notify = ns['_make_approval_notify'](self.adapter,self.run,_api_server=self.api)
        self.deadline = time.time()+60
        self.tasks = []
        self.releases = []

    async def asyncTearDown(self):
        for release in self.releases:release.set()
        if self.tasks:await asyncio.gather(*self.tasks,return_exceptions=True)
        self.modules.stop();self.store.close();self.tmp.cleanup()

    def start_call(self,request_id='original-request',permitted=True):
        release = threading.Event();self.releases.append(release)
        def guard():
            # Missing pinned tool guard is explicitly a wait/notify double.
            self.notify(dict(request_id=request_id,description='isolated native file effect'))
            if not release.wait(5):raise TimeoutError('Test continuation was not released')
            return permitted
        task = asyncio.create_task(asyncio.to_thread(self.bridge.gated_call,self.run,identity=self.identity,
             message_id='original-message',deadline=self.deadline,action_kind='isolated-file',
             action_args={'filename':'effect.txt'},guard=guard))
        self.tasks.append(task)
        return task,release

    async def enrolled(self):
        event = await asyncio.wait_for(self.queue.get(),5)
        self.assertEqual(event['event'],'approval.request')
        self.assertEqual((event['run_id'],event['session_id'],event['message_id']),('native-run','native-session','original-message'))
        a=self.authority.read(event['approval_id'],self.identity)
        self.assertEqual(a['request_id'],event['request_id']);self.assertEqual(a['receipt'],None)
        self.assertEqual(a['allowed_choices'],event['choices'])
        return a,event

    async def command(self,a,operation,key,**fields):
        payload=dict(approval_id=a['approval_id'],session_id=a['session_id'],run_id=a['run_id'],request_id=a['request_id'],
                     expected_version=a['version'],request_key=key,**fields)
        return await asyncio.to_thread(self.authority.call,operation,payload,self.identity),payload

    async def test_native_source_authorize_execute_replay_and_compensate(self):
        task,release=self.start_call();a,event=await self.enrolled()
        a,payload=await self.command(a,'decision','approve',choice='once')
        self.assertEqual(a['status'],'authorized');self.assertEqual(self.effects,[])
        self.assertEqual(self.native_calls,[dict(session_key='native-run',choice='once',resolve_all=False,request_id='original-request')])
        await asyncio.to_thread(self.authority.call,'decision',payload,self.identity)
        release.set();result=await task
        self.assertEqual(result['receipt']['content'],(self.root/'effect.txt').read_text())
        self.assertEqual(len(self.effects),1)
        # Same native request on a fresh adapter continuation cannot redispatch.
        replay,again=self.start_call();again.set()
        with self.assertRaises(u11.ApprovalError) as error:await replay
        self.assertEqual(error.exception.code,'NATIVE_REQUEST_RESOLVED')
        self.assertEqual(len(self.effects),1);self.assertEqual(len(self.native_calls),1)
        original=result['receipt'];result,_=await self.command(result,'undo','compensate')
        self.assertEqual(result['receipt'],original);self.assertEqual(result['undo']['status'],'compensated')
        self.assertFalse((self.root/'effect.txt').exists())
        self.assertEqual(self.authority.read(result['approval_id'],self.identity)['receipt'],original)
        print(json.dumps(dict(status='PASS',native_source=str(SOURCE),event=event,receipt=original,undo=result['undo']),sort_keys=True))

    async def test_cancel_after_authorize_prevents_original_effect(self):
        task,release=self.start_call();a,_=await self.enrolled()
        a,_=await self.command(a,'decision','approve',choice='once')
        a,_=await self.command(a,'undo','cancel')
        release.set();result=await task
        self.assertEqual(result['status'],'cancelled');self.assertEqual(self.effects,[])
        self.assertFalse((self.root/'effect.txt').exists())

    async def test_pending_cancel_and_replay_never_dispatch(self):
        task,release=self.start_call();a,_=await self.enrolled()
        a,payload=await self.command(a,'undo','cancel')
        await asyncio.to_thread(self.authority.call,'undo',payload,self.identity)
        release.set();self.assertEqual((await task)['status'],'cancelled')
        self.assertEqual(self.native_calls,[dict(session_key='native-run',choice='deny',resolve_all=False,request_id='original-request')])
        self.assertEqual(self.effects,[])

    async def test_unbound_native_notification_and_guard_fail_closed(self):
        with self.assertRaises(u11.ApprovalError) as error:self.notify(dict(request_id='unbound',description='write'))
        self.assertEqual(error.exception.code,'NATIVE_CALL_UNBOUND')
        with self.assertRaises(u11.ApprovalError) as error:
            self.bridge.gated_call(self.run,identity=self.identity,message_id='original-message',deadline=time.time()+60,
                action_kind='isolated-file',action_args={'filename':'effect.txt'},guard=lambda:True)
        self.assertEqual(error.exception.code,'NATIVE_PENDING_MISSING');self.assertEqual(self.effects,[])
        self.assertEqual(self.queue.qsize(),0)

    async def test_native_guard_interrupt_cannot_dispatch_authorized_effect(self):
        task,release=self.start_call(permitted=False);a,_=await self.enrolled()
        await self.command(a,'decision','approve',choice='once')
        release.set()
        with self.assertRaises(u11.ApprovalError) as error:await task
        self.assertEqual(error.exception.code,'NATIVE_GUARD_NOT_APPROVED')
        self.assertEqual(self.effects,[]);self.assertFalse((self.root/'effect.txt').exists())

    def test_source_patch_rejects_drift_without_writing(self):
        with self.assertRaises(ValueError):u11.patch_native_runs_source(self.original_source.replace('approval=event)','approval=dict(event))'))
        self.assertEqual(SOURCE.read_text(),self.original_source)
