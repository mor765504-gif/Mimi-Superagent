"""Pinned native guard/wait/dispatch -> real Core -> owned temporary file.

AST extraction executes the named native functions unchanged except the actual
patch. I/O/config/UI/model/backend discovery leaves are explicit doubles.
Consent, native queue first-settlement, Core transitions and effect dispatch are real.
"""
import ast
import asyncio
import contextlib
import contextvars
import dataclasses
import hashlib
import importlib.util
import inspect
import json
import logging
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
from typing import Any, Callable, Dict, List, Optional
import unittest
from unittest.mock import patch

ROOT=PosixPath('/private/var/folders/0q/mbzb046d4y91vmcf3dpmvbm00000gn/T/u11-a5-i0-wrapper-3hds55nq/lab/.local/backend')
LAB=ROOT.parent.parent
SUPPLIED=PosixPath('/private/var/folders/0q/mbzb046d4y91vmcf3dpmvbm00000gn/T/u11-a5-i0-wrapper-3hds55nq/native')
FETCHED=PosixPath('/private/var/folders/0q/mbzb046d4y91vmcf3dpmvbm00000gn/T/u11-a5-i0-wrapper-3hds55nq/native')
sys.path.insert(0,str(ROOT/'core'))
from assisthub_core.store import Store
spec=importlib.util.spec_from_file_location('u11_a3',ROOT/'deploy/hermes/patch_hermes_approval.py')
from deploy.hermes import patch_hermes_approval as u11


def selected(path,module,names):
    source=path.read_text();tree=ast.parse(source)
    nodes=[]
    for n in tree.body:
        targets=[]
        if isinstance(n,ast.Assign):targets=[t.id for t in n.targets if isinstance(t,ast.Name)]
        if isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name):targets=[n.target.id]
        if getattr(n,'name',None) in names or any(t in names for t in targets):nodes.append(n)
    # Keep native annotations lazy, as tool_executor does.
    future=ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[future]+nodes,type_ignores=[])),str(path),'exec'),module.__dict__)


class NativeCallPathTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='u11-a3-');self.root=Path(self.tmp.name)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.store.conn.executescript((ROOT/'core/assisthub_core/ui26_schema_approval.sql').read_text())
        self.effects=[];self.hooks=[];self.posts=[];self.results=[];self.tasks=[];self.releases=[];self.seen_requests=set();self.extra_args={}
        self.loop=asyncio.get_running_loop();self.queue=asyncio.Queue()
        self.file=self.root/'owned-effect.txt';self.file.write_text('original\n')
        self.command=shlex.quote(sys.executable)+' -c '+shlex.quote('from pathlib import Path; p=Path('+repr(str(self.file))+'); p.open("a").write("effect\\n")')
        self.config={'approvals':{'mode':'manual','timeout':2}}
        self.mods={};self.modules_patch=patch.dict(sys.modules,{})
        self.modules_patch.start()
        self.patch_root=self.root/'hermes'
        sources={
            'gateway/platforms/api_server.py':SUPPLIED/'gateway/platforms/api_server.py',
            'gateway/platforms/api_server_runs.py':SUPPLIED/'gateway/platforms/api_server_runs.py',
            'agent/tool_executor.py':SUPPLIED/'agent/tool_executor.py',
            'tools/approval_gateway_wait.py':SUPPLIED/'tools/approval_gateway_wait.py',
            'tools/terminal_tool.py':FETCHED/'tools/terminal_tool.py',
        }
        self.source_hashes={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources.values()}
        for path,source in sources.items():
            target=self.patch_root/path;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
        u11.apply_native_approval_patch(self.patch_root)
        patched={p:(self.patch_root/p).read_text() for p in sources}
        u11.apply_native_approval_patch(self.patch_root)
        self.assertEqual(patched,{p:(self.patch_root/p).read_text() for p in sources})
        for name in ['tools','agent','hermes_cli','gateway','tools.connectors','tools.connectors.gateway']:
            self.module(name,__path__=[])
        self.module('utils',is_truthy_value=lambda x:str(x).lower() in ('1','true','yes'),
                    env_var_enabled=lambda key:False)
        self.module('hermes_constants',get_hermes_home_override=lambda:None,hermes_home_key=lambda:'isolated-profile',
                    get_hermes_home=lambda:self.root)
        self.module('hermes_cli.config',cfg_get=lambda *a,**k:None,load_config_readonly=lambda:self.config)
        self.module('hermes_cli.lifecycle',invoke_hook=lambda name,**kw:self.hooks.append((name,kw)) or [],has_hook=lambda name:False)
        self.plugin_block=None;self.rewrite=None
        self.module('hermes_cli.plugins',_dispatch_pre_tool_call_hooks=lambda *a,**kw:(self.plugin_block,self.rewrite))
        self.module('hermes_cli.middleware',
            apply_tool_request_middleware=lambda name,args,**kw:SimpleNamespace(payload=args,trace=[]),
            run_tool_execution_middleware=lambda name,args,execute,**kw:execute(args))
        self.module('agent.relay_tools',execute=lambda name,args,execute,**kw:(execute(args),args))
        self.module('agent.redact',redact_sensitive_text=lambda v,**kw:v,redact_terminal_output=lambda v,command:v)
        self.module('gateway.run',_redact_approval_command=lambda v:v)
        self.module('gateway.session_context',get_session_env=lambda name,default='':{'HERMES_SESSION_PLATFORM':'desktop'}.get(name,default),clear_session_vars=lambda token:None)
        self.module('gateway.hosted_room_execution_policy',RoomExecutionPolicy=SimpleNamespace(from_mapping=lambda v:v),
            bind_room_execution_policy=lambda v:None,reset_room_execution_policy=lambda v:None,current_room_execution_policy=lambda:None)
        self.interrupted=False
        self.module('tools.interrupt',get_interrupt_reason=lambda:'user_stop' if self.interrupted else None,
            is_interrupted=lambda:self.interrupted,clear_current_thread_interrupt=lambda:None,
            acting_for_tid=contextvars.ContextVar('acting_for_tid',default=None))
        self.module('agent.deadline',MAX_SAFE_TIMEOUT_S=31536000,
            run_bounded_sync=lambda fn,*a,**kw:(fn(),SimpleNamespace(timed_out=False))[1])
        self.module('tools.thread_context',propagate_context_to_thread=lambda fn:fn)
        self.module('tools.ansi_strip',strip_ansi=lambda value:value)
        ctx=self.module('tools.approval_context');exec(compile((SUPPLIED/'tools/approval_context.py').read_text(),str(SUPPLIED/'tools/approval_context.py'),'exec'),ctx.__dict__)
        det=self.module('tools.approval_detection');exec(compile((FETCHED/'tools/approval_detection.py').read_text(),str(FETCHED/'tools/approval_detection.py'),'exec'),det.__dict__)
        self.assertTrue(det.detect_dangerous_command(self.command)[0],self.command)
        floors=self.module('tools.approval_floors');exec(compile((FETCHED/'tools/approval_floors.py').read_text(),str(FETCHED/'tools/approval_floors.py'),'exec'),floors.__dict__)
        human=self.module('tools.approval_human_wait');exec(compile((FETCHED/'tools/approval_human_wait.py').read_text(),str(FETCHED/'tools/approval_human_wait.py'),'exec'),human.__dict__)
        waiter=self.module('tools.approval_gateway_wait');exec(compile((self.patch_root/'tools/approval_gateway_wait.py').read_text(),str(self.patch_root/'tools/approval_gateway_wait.py'),'exec'),waiter.__dict__)
        self.module('tools.approval_prompt',_present_with_selected_transport=lambda **kw:None,
            _transport_choice=lambda *a,**kw:(None,None),prompt_dangerous_approval=lambda *a,**kw:(_ for _ in ()).throw(AssertionError('Unexpected CLI prompt')))
        self.module('tools.approval_smart',_smart_verdict=lambda *a,**kw:(_ for _ in ()).throw(AssertionError('No model calls allowed')))
        approval=self.module('tools.approval');exec(compile((SUPPLIED/'tools/approval.py').read_text(),str(SUPPLIED/'tools/approval.py'),'exec'),approval.__dict__)
        self.approval=approval
        batch=self.module('agent.terminal_approval_batch');exec(compile((FETCHED/'agent/terminal_approval_batch.py').read_text(),str(FETCHED/'agent/terminal_approval_batch.py'),'exec'),batch.__dict__)
        reg=self.module('tools.registry');exec(compile((FETCHED/'tools/registry.py').read_text(),str(FETCHED/'tools/registry.py'),'exec'),reg.__dict__)
        self.module('tools.connectors',is_connector_name=lambda name:False,dispatch_connector_call=lambda *a:None)
        self.module('tools.connectors.gateway.names',parse_connector_name=lambda name:None)
        self.module('acp_adapter.edit_approval',maybe_require_edit_approval=lambda *a:None)
        self.module('tools.file_tools_read_tracking',notify_other_tool_call=lambda *a:None)
        result=self.module('tools.terminal_tool_result',contextmanager=contextlib.contextmanager,json=json,os=os,re=__import__('re'),signal=__import__('signal'),Path=Path,
            _sudo_annotations=lambda command,output,env_type:(output,False,False),
            _apply_output_transform_hook=lambda command,output,*a:output,_truncate_head_tail=lambda output:output,
            _redact_spill_file=lambda *a:[],_verification_evidence=lambda *a:None,_failure_hint=lambda *a:None)
        selected(FETCHED/'tools/terminal_tool_result.py',result,{'_SIGNAL_EXIT_NOTES','_EXIT_CODE_SEMANTICS','_ENV_RECREATED_NOTE','_quiet','_interpret_signal_exit','_interpret_exit_code','finalize_foreground_result'})
        self.module('tools.ansi_strip',strip_ansi=lambda value:value)
        terminal=self.module('tools.terminal_tool',json=json,time=time,threading=threading,dataclass=dataclasses.dataclass,
            logger=logging.getLogger('native-terminal'),_PRE_EXEC_GUARD_MIN_TIMEOUT_S=30,
            _callback_tls=threading.local(),_check_all_guards_impl=approval.check_all_command_guards,
            tool_error=reg.tool_error,EnvironmentConnectionError=ConnectionError,
            finalize_foreground_result=result.finalize_foreground_result,
            _ui26_guarded_effect=lambda execute:execute(),_command_requires_pipe_stdin=lambda command:False,
            _yield_kwargs=lambda *a,**kw:{},_resolve_command_cwd=lambda **kw:kw['default_cwd'],
            record_session_cwd=lambda *a:None,_safe_command_preview=lambda command:command,
            _redact_terminal_error_text=lambda value:str(value))
        selected(self.patch_root/'tools/terminal_tool.py',terminal,{'_get_approval_callback','_docker_volume_uses_host_path','_docker_has_host_access','_check_all_guards','_Rejected','_ApprovalVerdict','_run_approval_guards','_error_json','_fatal_error_json','_run_foreground','_pre_exec_block','terminal_tool','_handle_terminal'})
        self.pre_exec_block=None
        terminal.gateway_lifecycle_block=lambda **kw:self.pre_exec_block
        terminal.self_repo_block=lambda **kw:None
        terminal._validate_workdir=lambda value:None
        plan=SimpleNamespace(config={},env_type='local',cwd=str(self.root),effective_task_id='native-session',effective_timeout=5,promoted_from_foreground_timeout=None)
        terminal._plan_execution=lambda *a,**kw:plan
        class OwnedEnvironment:
            def execute(env,command,**kw):
                self.effects.append(command)
                done=subprocess.run(command,shell=True,executable='/bin/sh',cwd=kw['cwd'],timeout=kw['timeout'],capture_output=True,text=True,stdin=subprocess.DEVNULL)
                return dict(output=done.stdout+done.stderr,returncode=done.returncode)
        terminal._acquire_env=lambda *a:OwnedEnvironment()
        reg.registry.register(name='terminal',toolset='terminal',schema={'name':'terminal','parameters':{'type':'object'}},handler=terminal._handle_terminal,check_fn=lambda:True)
        model=self.module('model_tools',json=json,time=time,dataclass=dataclasses.dataclass,asdict=dataclasses.asdict,
            contextmanager=contextlib.contextmanager,registry=reg.registry,logger=logging.getLogger('native-model'),
            _LEGACY_TOOL_ALIASES={},_AGENT_LOOP_TOOLS=set(),_READ_SEARCH_TOOLS=set(),
            coerce_tool_args=lambda name,args:args,_dispatch_bridge_tool=lambda *a:None,
            _emit_post_tool_call_hook=lambda **kw:self.posts.append(kw),tool_error=reg.tool_error)
        selected(FETCHED/'model_tools.py',model,{'_CallIds','_pre_dispatch_guards','_approval_observability','_execute_tool','_apply_transform_tool_result_hook','_elapsed_ms','handle_function_call'})
        model.suppress_post_tool_call_hook=contextlib.nullcontext
        te=self.module('agent.tool_executor',json=json,time=time,threading=threading,contextlib=contextlib,dataclass=dataclasses.dataclass,
            logger=logging.getLogger('native-tool'),INLINE_TOOL_EXECUTORS={},tool_hook_ids=lambda agent,task,call:dict(task_id=task,tool_call_id=call),
            _emit_terminal_post_tool_call=lambda *a,**kw:self.posts.append(kw),
            _run_with_activity_heartbeat=lambda agent,name,fn:fn(),_begin_tool_execution=lambda *a:None)
        selected(self.patch_root/'agent/tool_executor.py',te,{'_ToolCallRef','_ManagedToolResult','_blocked_tool_result','_pre_tool_block','_dispatch_authorized_once','_run_agent_tool_execution_middleware','_SequentialDispatch','_resolve_sequential_dispatch'})
        self.te=te;self.terminal=terminal;self.waiter=waiter
        web=SimpleNamespace(json_response=lambda value:SimpleNamespace(body=json.dumps(value).encode(),status=200))
        runs=self.module('gateway.platforms.api_server_runs',asyncio=asyncio,time=time,suppress=contextlib.suppress,web=web,
            logger=logging.getLogger('native-runs'),TERMINAL_STATUSES={'completed','cancelled','failed','interrupted'},
            _json_error=lambda fmt,message,code=None,status=400:SimpleNamespace(body=json.dumps({'error':message,'code':code}).encode(),status=status),
            _run_not_found=lambda fmt,run_id:SimpleNamespace(body=b'{}',status=404),_run_usage=lambda agent:{},_served_runtime=lambda agent:{})
        selected(self.patch_root/'gateway/platforms/api_server_runs.py',runs,{'_run_event','_make_approval_notify','_set_run_status','_load_owned_run','_mark_run_event','_handle_run_approval','_APPROVAL_CHOICE_ALIASES','_run_agent_sync'})
        api=self.module('u11_test_api')
        selected(SUPPLIED/'gateway/platforms/api_server.py',api,{'_approval_event_choices'})
        api._coerce_request_bool=lambda v,default=False:default if v is None else bool(v);api._openai_error=None
        api._publish_turn_process_ownership=lambda *a:None;api._clear_turn_process_ownership=lambda *a:None
        self.api=api;self.runs=runs
        self.adapter=SimpleNamespace(_run_statuses={'native-run':{'status':'running'}},_run_idempotency_ids=set(),
            _run_streams={'native-run':self.queue},_active_run_agents={},_active_run_tasks={},
            _run_approval_sessions={'native-run':'native-run'},_room_grant_token=lambda request:False,
            _check_run_auth=lambda request,permission:None,_request_owns_run=lambda request,run:run=='native-run',
            _profile_scope=lambda profile:contextlib.nullcontext(),_bind_api_server_session=lambda **kw:None)
        self.adapter._durable_run_status=lambda request,run:self.adapter._run_statuses.get(run)
        self.adapter._set_run_status=lambda *a,**kw:runs._set_run_status(self.adapter,*a,**kw)
        self.run=SimpleNamespace(run_id='native-run',session_id='native-session',approval_session_key='native-run',queue=self.queue,
            request_profile='native-profile',browser_control_principal=None,browser_control_transport_family=None,session_history_delivery=False,
            agent_kwargs={'room_dispatch':None},turn_author=None,user_message='owned file test',conversation_history=[],declared_selected=False)
        self.identity=dict(authenticated=True,principal='native-owner',profile='native-profile',allowed_sessions=['native-session'])
        def approve(run_id,choice,request_id):
            async def route():
                async def body():return dict(choice=choice,request_id=request_id)
                response=await runs._handle_run_approval(self.adapter,SimpleNamespace(match_info={'run_id':run_id},json=body),_api_server=api)
                if response.status!=200:raise RuntimeError(response.body)
                return json.loads(response.body)
            return asyncio.run_coroutine_threadsafe(route(),self.loop).result(5)
        self.authority=u11.ApprovalAuthority(self.store,approve=approve,stop=lambda run:dict(run_id=run,status='stopping'))
        self.support_compensation=True
        def compensation(run,ref):
            if not self.support_compensation:return None
            def compensate(args,receipt):
                if receipt['status']!='succeeded' or self.file.read_text()!='original\neffect\n':raise ValueError('Effect differs from controlled compensation contract')
                self.file.write_text('original\n')
                return dict(receipt_id='owned-file-compensation',status='compensated',original_receipt_id=receipt['receipt_id'])
            return compensate
        from deploy.mimi_cli.ui26_host import compose
        old=self.authority
        class Transport:
            def request(inner,service,path,method='GET',body=None):
                if path.endswith('/approval'):return old.approve('native-run',body['choice'],body['request_id'])
                if path.endswith('/stop'):return old.stop('native-run')
                return dict(run_id='native-run',status='running')
        class Host:
            store=self.store
            def bind_ui26(inner,*args):pass
        services=compose(Host(),lab_root=LAB,identity_for=lambda selector:self.identity,
            native_for=lambda identity:None,u01_request=lambda *a,**k:None,
            approval=dict(transport=Transport(),action_bindings={},native_adapter=self.adapter,
                identity_for_run=lambda run:self.identity,compensation_for_call=compensation))
        self.authority=services['approval']
        self.bridge=services['ui26.approval_bridge']
        self.assertIs(self.bridge.authority,self.authority)
        self.notify=runs._make_approval_notify(self.adapter,self.run,_api_server=api)
        self.guardrail_allows=True
        self.agent=SimpleNamespace(session_id='native-session',_context_engine_tool_names=set(),_memory_manager=None,quiet_mode=False,
            valid_tool_names=['terminal'],_interrupt_requested=False,
            _tool_guardrails=SimpleNamespace(before_call=lambda *a:SimpleNamespace(allows_execution=self.guardrail_allows,message='guardrail blocked')),
            _guardrail_block_result=lambda decision:json.dumps({'error':decision.message,'status':'blocked'}))

    def module(self,name,**values):
        module=ModuleType(name);module.__dict__.update(values);sys.modules[name]=module;self.mods[name]=module
        if '.' in name:
            parent,leaf=name.rsplit('.',1)
            if parent in self.mods:setattr(self.mods[parent],leaf,module)
        return module

    async def asyncTearDown(self):
        self.interrupted=True
        for release in self.releases:release.set()
        self.approval.unregister_gateway_notify('native-run')
        if self.tasks:await asyncio.wait_for(asyncio.gather(*self.tasks,return_exceptions=True),6)
        for path,digest in self.source_hashes.items():self.assertEqual(hashlib.sha256(Path(path).read_bytes()).hexdigest(),digest)
        self.modules_patch.stop();self.store.close();self.tmp.cleanup()

    def start(self,call_id='original-call',scope_block=None):
        ref=self.te._ToolCallRef('terminal',{'command':self.command,**self.extra_args},'native-session',call_id,[])
        def conversation(**kwargs):
            dispatch=self.te._resolve_sequential_dispatch(self.agent,ref,[])
            state=self.te._run_agent_tool_execution_middleware(self.agent,**ref.middleware_kwargs(),execute=dispatch.execute,scope_block=scope_block)
            self.results.append(state)
            return state.result
        self.agent.run_conversation=conversation
        task=asyncio.create_task(asyncio.to_thread(self.runs._run_agent_sync,self.adapter,self.run,self.agent,self.notify,_api_server=self.api))
        self.tasks.append(task);return task

    async def _published_pending(self):
        event=await asyncio.wait_for(self.queue.get(),5)
        while event['event']=='approval.responded':
            self.assertEqual(event['run_id'],'native-run')
            self.assertIn(event['request_id'],self.seen_requests)
            event=await asyncio.wait_for(self.queue.get(),5)
        self.assertEqual(event['event'],'approval.request')
        self.seen_requests.add(event['request_id'])
        a=self.authority.read(event['approval_id'],self.identity)
        self.assertEqual((a['session_id'],a['run_id'],a['request_id']),('native-session','native-run',event['request_id']))
        self.assertEqual(a['message_id_source'],'ui_only');self.assertEqual(a['message_id'],a['card_correlation_id'])
        self.assertEqual(a['receipt'],None);self.assertEqual(self.effects,[])
        return a,event

    async def _stable_native_pending(self,a):
        # Publication precedes _poll_event: its real deadline transaction advances
        # version even though no user has decided. Select that committed pending
        # state, rather than racing its version with the first decision. This is
        # test setup, not a retry/409 bypass in command_for or in the authority.
        deadline=time.monotonic()+3
        while True:
            current=self.authority.read(a['approval_id'],self.identity)
            self.assertEqual(tuple(current[k] for k in ('approval_id','session_id','run_id','request_id')),
                             tuple(a[k] for k in ('approval_id','session_id','run_id','request_id')))
            self.assertEqual(current['status'],'pending')
            self.assertIsNone(current['authorization']);self.assertIsNone(current['receipt'])
            if current.get('deadline_source')=='native_poll_event':return current
            self.assertLess(time.monotonic(),deadline,'Native waiter did not commit its deadline')
            await asyncio.sleep(.001)

    async def enrolled(self):
        a,event=await self._published_pending()
        return await self._stable_native_pending(a),event

    async def command_for(self,a,operation,key,**fields):
        payload=dict(approval_id=a['approval_id'],session_id=a['session_id'],run_id=a['run_id'],request_id=a['request_id'],expected_version=a['version'],request_key=key,**fields)
        return await asyncio.to_thread(self.authority.call,operation,payload,self.identity),payload

    def hold_effect(self):
        entered=threading.Event();release=threading.Event();self.releases.append(release)
        original=self.terminal._ui26_guarded_effect
        def barrier(execute):
            entered.set()
            if not release.wait(5):raise TimeoutError('Test effect barrier')
            return original(execute)
        self.terminal._ui26_guarded_effect=barrier
        return entered,release

    async def test_actual_native_approve_once_receipt_and_compensation(self):
        entered,release=self.hold_effect();task=self.start();a,event=await self.enrolled()
        a,payload=await self.command_for(a,'decision','approve',choice='once')
        self.assertEqual(a['status'],'authorized');self.assertIsNone(a['receipt'])
        self.assertTrue(await asyncio.to_thread(entered.wait,3));self.assertEqual(self.file.read_text(),'original\n')
        await asyncio.to_thread(self.authority.call,'decision',payload,self.identity)
        release.set();wire,_,_=await task
        self.assertEqual(json.loads(wire)['exit_code'],0);self.assertEqual(self.file.read_text(),'original\neffect\n');self.assertEqual(len(self.effects),1)
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(a['status'],'succeeded');self.assertEqual(a['receipt']['native_result'],wire)
        self.assertEqual(a['deadline_source'],'native_poll_event');self.assertEqual(a['native_decision']['choice'],'once')
        original=a['receipt'];a,_=await self.command_for(a,'undo','compensate')
        self.assertEqual(a['receipt'],original);self.assertEqual(a['undo']['original_receipt_id'],original['receipt_id']);self.assertEqual(self.file.read_text(),'original\n')
        replay=self.start()
        with self.assertRaises(u11.ApprovalError) as caught:await replay
        self.assertEqual(caught.exception.code,'NATIVE_CALL_REPLAY');self.assertEqual(len(self.effects),1)
        print(json.dumps(dict(case='actual_native_approve_once',status='PASS',event=event,wire=json.loads(wire),original_receipt=original,undo=a['undo']),sort_keys=True))

    async def test_actual_native_authorized_cancel_wins_before_effect(self):
        entered,release=self.hold_effect();task=self.start();a,_=await self.enrolled()
        a,_=await self.command_for(a,'decision','approve',choice='once')
        self.assertTrue(await asyncio.to_thread(entered.wait,3))
        a,_=await self.command_for(a,'undo','cancel');release.set();wire,_,_=await task
        self.assertEqual(json.loads(wire)['status'],'cancelled');self.assertEqual(self.effects,[]);self.assertEqual(self.file.read_text(),'original\n')
        self.assertIsNone(self.authority.read(a['approval_id'],self.identity)['receipt'])

    async def test_actual_native_pending_cancel_duplicate_and_deny(self):
        task=self.start();a,_=await self.enrolled();a,payload=await self.command_for(a,'undo','cancel')
        await asyncio.to_thread(self.authority.call,'undo',payload,self.identity)
        wire,_,_=await task
        self.assertEqual(json.loads(wire)['status'],'blocked');self.assertEqual(self.effects,[])
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(a['status'],'cancelled');self.assertEqual(a['native_decision']['choice'],'deny')

    async def test_actual_native_timeout_uses_configured_waiter(self):
        self.config['approvals']['timeout']=1
        started=time.monotonic();task=self.start();a,_=await self.enrolled()
        wire,_,_=await task;elapsed=time.monotonic()-started
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertGreaterEqual(elapsed,1);self.assertLess(elapsed,4)
        self.assertEqual(a['status'],'expired');self.assertFalse(a['native_decision']['resolved'])
        self.assertEqual(json.loads(wire)['status'],'blocked');self.assertEqual(self.effects,[])
        a,_=await self.command_for(a,'decision','late',choice='once')
        self.assertEqual(a['status'],'expired');self.assertEqual(self.approval._gateway_queues,{})

    async def test_actual_native_interruption_does_not_run(self):
        task=self.start();a,_=await self.enrolled();self.interrupted=True
        wire,_,_=await task;a=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(a['status'],'cancelled');self.assertEqual(json.loads(wire)['status'],'blocked');self.assertEqual(self.effects,[])

    async def test_actual_native_irreversible_preserves_original_result(self):
        self.support_compensation=False
        task=self.start();a,_=await self.enrolled();await self.command_for(a,'decision','approve',choice='once');wire,_,_=await task
        a=self.authority.read(a['approval_id'],self.identity);original=a['receipt']
        a,_=await self.command_for(a,'undo','undo')
        self.assertEqual(a['undo']['status'],'irreversible');self.assertEqual(a['receipt'],original)
        self.assertEqual(self.file.read_text(),'original\neffect\n');self.assertEqual(original['native_result'],wire)

    async def test_native_enrollment_deadline_update_rejects_stale_then_fresh_decision(self):
        # Force the exact Linux a6 window: Core read -> native deadline save ->
        # decision using that read. No sleeps are used to create the interleaving.
        reached=threading.Event();release=threading.Event();updated=threading.Event()
        self.releases.append(release)
        update=self.waiter._ui26_wait_deadline
        def barrier(event,deadline):
            reached.set()
            if not release.wait(5):raise TimeoutError('Native deadline test barrier')
            update(event,deadline)
            updated.set()
        self.waiter._ui26_wait_deadline=barrier
        entered,effect_release=self.hold_effect()
        task=self.start();stale,event=await self._published_pending()
        self.assertTrue(await asyncio.to_thread(reached.wait,3))
        self.assertEqual(stale['version'],1);self.assertNotIn('deadline_source',stale)
        release.set();self.assertTrue(await asyncio.to_thread(updated.wait,3))
        with self.assertRaises(u11.ApprovalError) as error:
            await self.command_for(stale,'decision','same-request',choice='once')
        self.assertEqual(error.exception.status,409);self.assertEqual(error.exception.code,'VERSION_CONFLICT')
        self.assertEqual(self.effects,[]);self.assertEqual(self.file.read_text(),'original\n')
        self.assertEqual(self.authority.conn.execute('SELECT count(*) FROM ui26_approval_requests').fetchone()[0],0)
        self.assertFalse(any(name=='post_approval_response' for name,_ in self.hooks))
        current=await self._stable_native_pending(stale)
        self.assertGreater(current['version'],stale['version'])
        authorized,payload=await self.command_for(current,'decision','same-request',choice='once')
        self.assertEqual(authorized['status'],'authorized');self.assertIsNone(authorized['receipt'])
        self.assertTrue(await asyncio.to_thread(entered.wait,3))
        await asyncio.to_thread(self.authority.call,'decision',payload,self.identity)
        self.assertEqual(self.file.read_text(),'original\n')
        effect_release.set();wire,_,_=await task
        final=self.authority.read(current['approval_id'],self.identity)
        self.assertEqual(final['request_id'],event['request_id']);self.assertEqual(final['status'],'succeeded')
        self.assertEqual(final['receipt']['native_result'],wire);self.assertEqual(json.loads(wire)['exit_code'],0)
        self.assertEqual(self.file.read_text(),'original\neffect\n');self.assertEqual(len(self.effects),1)
        self.assertEqual(self.authority.conn.execute('SELECT count(*) FROM ui26_approval_requests').fetchone()[0],1)
        self.assertEqual(sum(name=='post_approval_response' for name,_ in self.hooks),1)
        print(json.dumps(dict(case='deadline_version_boundary',stale_version=stale['version'],
            stable_version=current['version'],conflict=error.exception.code,approval=final),sort_keys=True))

    async def test_actual_native_scope_plugin_guardrail_and_floor_blocks(self):
        for index,kind in enumerate(('scope','plugin','guardrail','deny_rule','pre_exec')):
            self.plugin_block='plugin refused' if kind=='plugin' else None
            self.guardrail_allows=kind!='guardrail'
            self.config['approvals']['deny']=['*'] if kind=='deny_rule' else []
            self.pre_exec_block=json.dumps({'status':'blocked','error':'native pre-exec security'}) if kind=='pre_exec' else None
            wire,_,_=await self.start('blocked-'+str(index),scope_block='scope refused' if kind=='scope' else None)
            self.assertTrue(json.loads(wire).get('error'),(kind,wire));self.assertEqual(self.effects,[])
            self.assertEqual(self.queue.qsize(),0)

    async def test_native_first_settlement_accepts_answer_in_timeout_drop_gap(self):
        self.config['approvals']['timeout']=1
        reached=threading.Event();release=threading.Event();self.releases.append(release)
        original=self.waiter._cancel_cause
        def gap(state,entry):
            result=original(state,entry)
            if state=='timeout':
                reached.set()
                if not release.wait(5):raise TimeoutError('First-settlement test barrier')
            return result
        self.waiter._cancel_cause=gap
        task=self.start();a,_=await self.enrolled()
        self.assertTrue(await asyncio.to_thread(reached.wait,3))
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertGreater(time.time(),a['deadline']);self.assertEqual(a['status'],'pending')
        # The actual native resolver commits under its real queue lock before
        # _drop_entry. Core must not invent a stricter absolute-deadline rule.
        await self.command_for(a,'decision','gap-answer',choice='once')
        release.set();wire,_,_=await task
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(a['status'],'succeeded');self.assertTrue(a['native_decision']['resolved'])
        self.assertEqual(json.loads(wire)['exit_code'],0);self.assertEqual(len(self.effects),1)

    async def test_two_native_prompts_share_one_effect_and_one_compensation(self):
        def plugin(name,args,**kw):
            decision=self.approval.request_tool_approval(name,'controlled plugin gate',rule_key='owned-gate')
            return (None if decision['approved'] else decision['message']),None
        self.mods['hermes_cli.plugins']._dispatch_pre_tool_call_hooks=plugin
        task=self.start();first,_=await self.enrolled()
        await self.command_for(first,'decision','plugin-approve',choice='once')
        second,_=await self.enrolled();await self.command_for(second,'decision','terminal-approve',choice='once')
        wire,_,_=await task
        first=self.authority.read(first['approval_id'],self.identity);second=self.authority.read(second['approval_id'],self.identity)
        self.assertEqual(first['receipt'],second['receipt']);self.assertEqual(len(self.effects),1)
        self.assertEqual(first['receipt']['native_result'],wire)
        first,_=await self.command_for(first,'undo','group-compensate')
        second=self.authority.read(second['approval_id'],self.identity)
        second,_=await self.command_for(second,'undo','group-compensate-retry')
        self.assertEqual(first['undo'],second['undo']);self.assertEqual(first['undo']['status'],'compensated')
        self.assertEqual(self.file.read_text(),'original\n')

    async def test_persistent_tool_identity_replay_cannot_dispatch_after_remount(self):
        task=self.start();a,_=await self.enrolled();await self.command_for(a,'decision','approve',choice='once');await task
        # A fresh authority loses closures, but retains the real Core record.
        self.authority=u11.ApprovalAuthority(self.store,approve=self.authority.approve,stop=self.authority.stop)
        del self.adapter._ui26_approval_bridge
        self.bridge=u11.install_native_approval_bridge(self.adapter,self.authority,identity_for_run=lambda run:self.identity)
        with self.assertRaises(u11.ApprovalError) as error:await self.start()
        self.assertEqual(error.exception.code,'NATIVE_CALL_REPLAY');self.assertEqual(len(self.effects),1)

    async def test_native_failed_result_is_execution_receipt_not_authorization(self):
        self.command+='; exit 7'
        task=self.start();a,_=await self.enrolled();await self.command_for(a,'decision','approve',choice='once');wire,_,_=await task
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(json.loads(wire)['exit_code'],7);self.assertEqual(a['status'],'failed')
        self.assertEqual(a['authorization']['status'],'accepted');self.assertEqual(a['receipt']['native_result'],wire)
        self.assertEqual(len(self.effects),1)

    async def test_native_session_choice_keeps_native_scope_for_new_call(self):
        task=self.start();a,_=await self.enrolled();await self.command_for(a,'decision','session',choice='session');await task
        self.assertTrue(self.approval._session_approved['native-run'])
        wire,_,_=await self.start('second-distinct-native-call')
        self.assertEqual(json.loads(wire)['exit_code'],0);self.assertEqual(len(self.effects),2)
        self.assertEqual(self.file.read_text(),'original\neffect\neffect\n')
        # Native existing session permission produced no second pending request.
        self.assertEqual(len(self.authority.list(self.identity,'native-session')['items']),1)

    async def test_native_room_choice_and_target_are_restricted(self):
        self.run.agent_kwargs={'room_dispatch':{},'room_execution_policy':{}}
        self.adapter._room_grant_token=lambda request:True
        task=self.start();a,event=await self.enrolled()
        self.assertEqual(event['choices'],['once','deny'])
        with self.assertRaises(u11.ApprovalError) as choice:
            await self.command_for(a,'decision','room-wide',choice='session')
        self.assertEqual(choice.exception.code,'CHOICE_FORBIDDEN')
        bad=dict(approval_id=a['approval_id'],session_id=a['session_id'],run_id='wrong-run',request_id=a['request_id'],expected_version=a['version'],request_key='wrong-target',choice='once')
        with self.assertRaises(u11.ApprovalError) as target:
            await asyncio.to_thread(self.authority.call,'decision',bad,self.identity)
        self.assertEqual(target.exception.code,'TARGET_MISMATCH')
        await self.command_for(a,'decision','room-once',choice='once');await task
        self.assertEqual(len(self.effects),1)

    async def test_native_background_start_is_unknown_not_completed(self):
        self.extra_args={'background':True}
        self.terminal.spawn_background_process=lambda **kw:json.dumps({'status':'running','session_id':'owned-background','output':''})
        task=self.start();a,_=await self.enrolled();await self.command_for(a,'decision','background',choice='once');wire,_,_=await task
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(a['status'],'unknown');self.assertEqual(a['receipt']['native_result'],wire)
        self.assertEqual(json.loads(wire)['status'],'running');self.assertEqual(self.effects,[])

    async def test_native_original_exception_wire_and_failed_receipt_survive(self):
        self.extra_args={'background':True}
        def backend(**kw):raise ValueError('owned-native-start-failure')
        self.terminal.spawn_background_process=backend
        task=self.start();a,_=await self.enrolled();await self.command_for(a,'decision','background',choice='once');wire,_,_=await task
        a=self.authority.read(a['approval_id'],self.identity)
        self.assertEqual(a['status'],'failed');self.assertEqual(a['receipt']['error_type'],'ValueError')
        self.assertIn('owned-native-start-failure',json.loads(wire)['error']);self.assertEqual(self.effects,[])

    async def test_source_drift_is_atomic_before_any_write(self):
        incomplete=self.root/'incomplete'
        only=incomplete/'gateway/platforms/api_server_runs.py';only.parent.mkdir(parents=True)
        shutil.copyfile(SUPPLIED/'gateway/platforms/api_server_runs.py',only)
        original=only.read_bytes()
        with self.assertRaises(ValueError):u11.apply_native_approval_patch(incomplete)
        self.assertEqual(only.read_bytes(),original)
        target=self.patch_root/'tools/terminal_tool.py';target.write_text(target.read_text().replace('verdict = _run_approval_guards','verdict = different_guard'))
        before={str(p):p.read_bytes() for p in self.patch_root.rglob('*.py')}
        with self.assertRaises(ValueError):u11.apply_native_approval_patch(self.patch_root)
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.patch_root.rglob('*.py')})
