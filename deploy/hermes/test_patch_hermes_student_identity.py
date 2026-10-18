"""Bounded c075 native methods -> loaded hook -> real broker -> local released Core.

AST-selected native code is executed verbatim (or installer-patched). SessionSource,
plugin registry/load, native policy inputs, presentation and ordinary agent are
labelled support fixtures. No installed Hermes, deeper agent loop or live send.
"""
import ast
import asyncio
from contextlib import suppress
import dataclasses
from datetime import datetime
from enum import Enum
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
REPO=HERE.parents[1]
PIN=Path('/tmp/assisthub-state-20261007/U-admission-pin-c075')
STATE=Path('/tmp/assisthub-state-20261007')
TARGETS=('plugins/platforms/feishu/adapter.py','gateway/run_inbound.py','gateway/run_busy.py','gateway/run_turn.py')


class StudentPatchContractTests(unittest.TestCase):
    """Pure patch contracts, not native/session/socket acceptance."""
    def setUp(self):
        self.patcher = load(HERE/'patch_hermes_student_identity.py', 'b15_patch_contract')
        self.addCleanup(lambda:sys.modules.pop('b15_patch_contract', None))
        namespace = {}
        exec('class Bound:\n'+self.patcher.INBOUND_HELPERS, namespace)
        self.bound = namespace['Bound']

    def test_partial_failed_and_unknown_can_never_be_completed_or_refused(self):
        for status in ('partial', 'unknown', 'failed', 'unavailable'):
            self.assertEqual(self.bound._hm_student_receipt_state(
                {'status':status, 'applied':False}), 'unknown')
        self.assertEqual(self.bound._hm_student_receipt_state({'applied':False}), 'refused')
        self.assertEqual(self.bound._hm_student_receipt_state({'status':'ok'}), 'completed')
        with self.assertRaises(ValueError):
            self.bound._hm_student_receipt_state({'status':'invented-success'})

    def test_ics_arguments_are_exact_and_do_not_admit_paths_or_other_inputs(self):
        self.assertTrue(self.bound._hm_student_arguments_valid(
            'import_student_ics', {'input_selector':'school'}))
        for args in ({}, {'input_selector':'/tmp/input.ics'},
                     {'input_selector':'school', 'owner':'foreign'}, {'input_selector':True}):
            self.assertFalse(self.bound._hm_student_arguments_valid('import_student_ics', args))

    def test_exact_plugin_audit_refuses_changed_bytes_without_writes(self):
        self.patcher.audit_school_plugin(HERE)
        with tempfile.TemporaryDirectory(prefix='b15-plugin-', dir='/tmp') as tmp:
            root = Path(tmp).resolve()
            path = root/'plugins/school_ingress/__init__.py'
            path.parent.mkdir(parents=True)
            path.write_bytes((HERE/'plugins/school_ingress/__init__.py').read_bytes()+b'\n# changed\n')
            with self.assertRaisesRegex(ValueError, 'student_school_plugin_audit_mismatch'):
                self.patcher.audit_school_plugin(root)


def load(path,name):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module
    spec.loader.exec_module(module)
    return module


def selected(source,class_name,names,filename,namespace):
    cls=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name==class_name)
    cls.bases=[]
    cls.body=[n for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and
              (n.name in names or n.name.startswith(('_hm_student','_student_','_run_student')))]
    tree=ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0),cls],type_ignores=[])
    exec(compile(ast.fix_missing_locations(tree),str(filename),'exec'),namespace)
    return namespace[class_name]


class Platform(Enum):
    FEISHU='feishu';LARK='lark';TELEGRAM='telegram';SLACK='slack'


class StudentNativeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='U-native-terminal-',dir=STATE)
        self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
        self.trace=[];self.effects=[];self.sent=[];self.agent_calls=[]
        modules={name:ModuleType(name) for name in ('gateway','gateway.session','gateway.platforms',
            'gateway.platforms.base','gateway.run','hermes_cli','hermes_cli.plugins','hermes_cli.lifecycle',
            'agent','agent.estop','tools','tools.slash_confirm','tools.approval',
            'gateway.run_turn_followup_ack','gateway.run_inbound')}
        for name in ('gateway','gateway.platforms','hermes_cli','agent','tools'):modules[name].__path__=[]
        modules['gateway.session'].SessionSource=SimpleNamespace  # unprovided leaf type only
        self.modules=modules
        self.module_patch=patch.dict(sys.modules,modules);self.module_patch.start();self.addCleanup(self.module_patch.stop)
        event=load(PIN/'gateway/platforms/event.py','gateway.platforms.event')
        self.Event,self.Type=event.MessageEvent,event.MessageType
        identity_source=(PIN/'gateway/session_identity.py').read_text()
        identity=ModuleType('gateway.session_identity');identity.__file__=str(PIN/'gateway/session_identity.py')
        sys.modules[identity.__name__]=identity;self.addCleanup(lambda:sys.modules.pop(identity.__name__,None))
        nodes=[n for n in ast.parse(identity_source).body if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in ('RoutingIdentity','identity_of')]
        identity.__dict__.update(dataclass=dataclasses.dataclass,field=dataclasses.field,Path=Path,weakref=__import__('weakref'),_IDENTITY_ATTR='_identity')
        tree=ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0)]+nodes,type_ignores=[])
        exec(compile(ast.fix_missing_locations(tree),identity.__file__,'exec'),identity.__dict__)
        self.identity=identity
        self.context=load(PIN/'gateway/session_context.py','gateway.session_context')
        self.addCleanup(lambda:sys.modules.pop('gateway.session_context',None))
        modules['gateway'].session_context=self.context
        # Exact native command registry; two unprovided utility constants/functions are inert support.
        commands=ModuleType('hermes_cli.commands');commands.__file__=str(PIN/'hermes_cli/commands.py')
        sys.modules[commands.__name__]=commands;self.addCleanup(lambda:sys.modules.pop(commands.__name__,None))
        tree=ast.parse(Path(commands.__file__).read_text())
        tree.body=[n for n in tree.body if not isinstance(n,ast.ImportFrom) or n.module not in ('utils','hermes_constants')]
        commands.__dict__.update(is_truthy_value=lambda value:bool(value),INDICATOR_STYLES=('minimal',))
        exec(compile(tree,commands.__file__,'exec'),commands.__dict__)
        self.commands=commands
        base=modules['gateway.platforms.base'];base.MessageType=self.Type;base.EphemeralReply=str
        base_source=(PIN/'gateway/platforms/base.py').read_text()
        merge=next(n for n in ast.parse(base_source).body if isinstance(n,ast.FunctionDef) and n.name=='merge_pending_message_event')
        base.__dict__.update(_append_text=lambda a,b:(a+'\n'+b if a else b))
        exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0),merge],type_ignores=[])),str(PIN/'gateway/platforms/base.py'),'exec'),base.__dict__)
        base.merge_pending_message_event=base.__dict__['merge_pending_message_event']
        run=modules['gateway.run'];run._AGENT_PENDING_SENTINEL=object()
        run._is_slack_ignored_channel=lambda *a:False
        run._build_media_placeholder=lambda event:'[media]'
        run._dequeue_pending_event=lambda adapter,key:adapter._pending_messages.pop(key,None)
        run._is_control_interrupt_message=lambda text:False
        run._preserve_queued_followup_history_offset=lambda a,b:b
        modules['agent.estop'].paused_reply=lambda:self.pause
        modules['tools.slash_confirm'].get_pending=lambda key:None
        modules['tools.approval'].has_blocking_approval=lambda key:False
        self.pause=None
        self.plugin=load(HERE/'plugins/school_ingress/__init__.py','student_native_loaded_school')
        self.addCleanup(lambda:sys.modules.pop(self.plugin.__name__,None))
        self.hooks={}
        self.plugin.register(SimpleNamespace(register_hook=lambda n,h:self.hooks.setdefault(n,[]).append(h)))
        modules['hermes_cli.plugins'].iter_hook_callbacks=lambda name:tuple(self.hooks.get(name,()))
        async def lifecycle(name,**kwargs):
            # Synthetic PluginManager selection, actual registered callbacks executed.
            self.trace.append(('hook',name,getattr(kwargs.get('event'),'message_id',None)))
            values=[]
            for callback in self.hooks.get(name,()):
                value=callback(**kwargs)
                if asyncio.iscoroutine(value):value=await value
                values.append(value)
            return values
        modules['hermes_cli.lifecycle'].ainvoke_hook=lifecycle
        modules['hermes_cli.plugins'].fire_pre_command_hook=lambda **kwargs:None
        self.patcher=load(HERE/'patch_hermes_student_identity.py','student_native_patcher') if (HERE/'patch_hermes_student_identity.py').exists() else None
        self.native_root=self.copied_pin()
        if self.patcher:self.patcher.install(self.native_root)
        self.sources={name:(self.native_root/name).read_text() for name in TARGETS}
        namespace=dict(asyncio=asyncio,suppress=suppress,dataclasses=dataclasses,time=time,os=os,
            logger=logging.getLogger('student-native-test'),MessageType=self.Type,Platform=Platform,EphemeralReply=str,
            display_kind_for_event=lambda event:'human',diagnostic_metadata=lambda event:{},ProcessingOutcome=event.ProcessingOutcome,
            TurnLeaseTimeoutError=type('TurnLeaseTimeoutError',(Exception,),{}))
        inbound=selected(self.sources[TARGETS[1]],'GatewayInboundMixin',
            {'_handle_message','_hm_admit_event','_hm_pre_gateway_dispatch_hook','_hm_estop_gate','_hm_estop_turn_allowed',
             '_hm_handle_running_session_message','_hm_merge_pending_for_source','_hm_busy_slash_or_photo','_hm_resolve_command',
             '_hm_dispatch_idle_commands','_hm_quick_commands'},self.native_root/TARGETS[1],dict(namespace))
        busy=selected(self.sources[TARGETS[2]],'GatewayBusySessionMixin',
            {'_enqueue_fifo','_queue_depth','_overflow_queue','_queue_or_replace_pending_event','_promote_queued_event',
             '_send_busy_reply','_busy_reply_to'},self.native_root/TARGETS[2],dict(namespace))
        busy._SECURITY_METADATA_KEYS=();busy._BUSY_QUEUE_MAX_PENDING=32
        turn=selected(self.sources[TARGETS[3]],'GatewayTurnMixin',
            {'_run_agent_queued_followup','_run_agent_drain_pending','_run_agent_fire_pending_interrupt'},self.native_root/TARGETS[3],dict(namespace))
        env=selected((PIN/'gateway/run.py').read_text(),'GatewayRunner',{'_set_session_env','_clear_session_env'},PIN/'gateway/run.py',dict(namespace))
        outer=self
        class Runner(inbound,busy,turn,env):
            _MAX_INTERRUPT_DEPTH=10
            def __init__(self):
                self.config=SimpleNamespace(multiplex_profiles=False);self.mode='queue';self.authorized=True;self.bot_allowed=True
                self._draining=False;self._external_drain_active=False;self.running=False
                self.state=SimpleNamespace(turn=SimpleNamespace(agent=object()),conversation=SimpleNamespace(queued_events=[]),
                    persistent=SimpleNamespace(update_prompt_pending=False))
                self.adapter=SimpleNamespace(_pending_messages={},_active_sessions={},_send_with_retry=self.send)
                self.adapters={Platform.FEISHU:self.adapter}
            async def send(self,**kwargs):outer.sent.append(kwargs)
            def _scale_to_zero_note_real_inbound(self):pass
            def _is_user_authorized_for_source(self,source):outer.trace.append(('auth',source.message_id));return self.authorized
            def _admit_bot_message_for_source(self,source):return self.bot_allowed
            def _session_key_for_source(self,source):return 'session:'+source.chat_id
            def _peek_session_state(self,key):return self.state
            def _session_state(self,key):return self.state
            def _is_session_running(self,key):return self.running
            def _effective_busy_input_mode(self,source):return self.mode
            def _delivery_adapter_for(self,source):return self.adapter
            def _pending_event_audio_paths(self,event):return []
            def _reply_anchor_for_event(self,event):return event.message_id
            def _thread_metadata_for_source(self,*a):return {}
            def _check_slash_access(self,*a):return None
            def _hm_evict_idle_stale_agent(self,*a):pass
            def _hm_evict_reaped_agent(self,*a):pass
            def _is_telegram_topic_root_lobby(self,*a):return False
            def _claim_active_session_slot(self,*a):return None,None
            def _hm_rescue_orphaned_fifo(self,event,source,internal,key):return event,source,internal
            def _persist_active_agents(self):pass
            def _begin_session_run_generation(self,*a):return 1
            def _restore_pending_one_turn_model_override(self,*a):pass
            async def _clear_durable_active_turn(self,*a):pass
            def _release_running_agent_state(self,*a,**kw):pass
            def _release_turn_lease(self,*a):pass
            async def _handle_message_with_agent(self,event,*a):
                raise AssertionError('AIAgent Student fallthrough')
            def _intake_adapter_for(self,source):return self.adapter
            async def _hm_pending_reply_intercepts(self,*a):return None
            async def _hm_command_hooks(self,*a):return False,None,None
            async def _hm_dispatch_canonical_command(self,event,source,key,canonical):
                if canonical=='stop':return True,'native-stop'
                return False,None
            async def _hm_dispatch_quick_and_plugin_commands(self,event,source,command):
                return (True,'native-unknown-slash',command) if command else (False,None,command)
            async def _run_in_executor_with_context(self,*a):return None
            def _hm_skill_slash_rewrite(self,*a):return None
            async def _run_agent_deliver_first_response(self,*a):outer.trace.append(('parent-delivery',))
            async def _prepare_profile_scoped_inbound_message_text(self,**kw):return kw['event'].text
            async def _refresh_agent_cache_message_count(self,*a):pass
            def _is_goal_continuation_event(self,event):return False
            async def _run_agent(self,**kwargs):
                outer.agent_calls.append(kwargs)
                if (kwargs.get('message') or '').startswith('student '):raise AssertionError('AIAgent Student fallthrough')
                return {'final_response':'ordinary','messages':[]}
        self.runner=Runner()
        async def ack(*a):pass
        modules['gateway.run_turn_followup_ack']._run_followup_processing_hook=ack
        modules['gateway.run_turn_followup_ack']._followup_cancel_outcome=lambda a:None
        modules['gateway.run_inbound'].strip_discord_triggering_note=lambda event,text:text
        self.feishu=selected(self.sources[TARGETS[0]],'FeishuAdapter',
            {'_dispatch_inbound_event','_enqueue_text_event','_dispatch_text_batch','_text_batch_is_compatible',
             '_schedule_text_batch_flush','_reschedule_batch_task','_pop_text_batch',
             '_flush_text_batch','_flush_text_batch_now'},self.native_root/TARGETS[0],dict(namespace))
        original_base=selected(base_source,'BasePlatformAdapter',{'_flush_text_batch_now','_flush_text_batch','_text_batch_delay_for'},PIN/'gateway/platforms/base.py',dict(namespace))
        class Feishu(self.feishu,original_base):pass
        self.feishu_adapter=Feishu();self.feishu_adapter.name='fixture';self.feishu_adapter._SPLIT_THRESHOLD=99999
        for attr in ('_pending_text_batches','_pending_text_batch_tasks','_pending_text_batch_counts'):setattr(self.feishu_adapter,attr,{})
        self.feishu_adapter._text_batch_delay_seconds=3600;self.feishu_adapter._text_batch_split_delay_seconds=3600
        self.feishu_adapter._text_batch_max_messages=10;self.feishu_adapter._text_batch_max_chars=10000
        self.feishu_adapter._text_batch_key=lambda event:'session:'+event.source.chat_id
        self.feishu_adapter._should_batch_media_event=lambda event:False
        self.arrivals=[]
        async def native_entry(event):
            self.arrivals.append((event,event.text,event.message_id,event.source.message_id))
            if event.text.startswith('student ') or event.text.startswith('/'):return await self.runner._handle_message(event)
        self.feishu_adapter._handle_message_with_guards=native_entry
        self.namespace=namespace
        from assisthub_core import admin_cases,server,store
        for module in (admin_cases,server,store):
            self.assertEqual(Path(module.__file__).resolve(),REPO/'core/assisthub_core'/(module.__name__.rsplit('.',1)[-1]+'.py'))
        from assisthub_core.server import CoreServer
        from adapters.secretary_school.turn_auth import TurnSigner,TurnVerifier
        from adapters.secretary_school.core_runtime import StudentCreateIntentVerifier
        from adapters.secretary_school.service import StudentHostAssembly
        from adapters.secretary_school.runtime import SchoolBroker
        from adapters.secretary_school.broker import BrokerServer
        from assisthub_core.core_protocol import CoreClient
        self.key=b'k'*32;self.verifier=TurnVerifier(self.key,owner='owner',chat='chat')
        self.signer=TurnSigner(self.key,owner='owner',chat='chat')
        self.config={'checkpoint_dir':str(self.root/'cp'),'school_grants':{},'deadline_bindings':[],
            'admin_grants':{'admin':{'owner_ref':'legacy','scope':'shared','mail_account_ref':'fixture@example.test',
            'operations':['create_admin_case','read_admin_case']}}}
        self.core=CoreServer(self.root/'c.db',self.root/'b',self.root/'w.sock',host_socket_path=self.root/'h.sock',
            service_scopes={},student_pack=self.config,student_turn_verifier=StudentCreateIntentVerifier(self.verifier))
        self.core.start();self.addCleanup(self.core.stop)
        self.assembly=StudentHostAssembly(self.core.store,self.config,host_socket=str(self.root/'h.sock'),
            verifier=self.verifier,moodle_port=None,client=CoreClient(self.root/'h.sock'))
        async def no_provider(*a):raise AssertionError('provider entered')
        self.broker=SchoolBroker(self.core.store,self.verifier,provider_env={},spool_dir=self.root/'usage',student=self.assembly,transport=no_provider)
        actual=self.broker.call
        async def record(name,args,credential):
            self.effects.append((name,args,credential['claims']['event']))
            self.trace.append(('broker',credential['claims']['event']['event_id']))
            return await actual(name,args,credential)
        self.broker.call=record
        self.server=BrokerServer(self.root/'s.sock',self.broker,school_uid=os.geteuid());self.server.start();self.addCleanup(self.server.stop)
        config={'SCHOOL_OWNER_ID':'owner','SCHOOL_CHAT_ID':'chat','SCHOOL_BROKER_SOCKET':str(self.root/'s.sock')}
        for name,value in (('binding',config),('signer',self.signer)):
            control=patch.object(self.plugin,name,return_value=value);control.start();self.addCleanup(control.stop)
        self.addCleanup(lambda:sys.modules.pop('gateway.platforms.event',None))

    def event(self,event_id='one',text='student case create admin {"kind":"visa","subject":"Visa"}',**changes):
        source=SimpleNamespace(platform=Platform.FEISHU,profile='school',user_id='owner',chat_id='chat',message_id=event_id,
            chat_type='group',user_name='fixture',chat_name='fixture',thread_id=None,user_id_alt=None,scope_id=None,parent_chat_id=None)
        source._identity=self.identity.RoutingIdentity('school','school',self.root,self.root,multiplexed=False)
        event=self.Event(text=text,source=source,message_id=event_id)
        for key,value in changes.items():
            if hasattr(source,key):setattr(source,key,value)
            else:setattr(event,key,value)
        return event

    def cases(self):
        with self.core.store._lock:return [dict(row) for row in self.core.store.conn.execute('SELECT * FROM cases')]

    def turn_ctx(self):
        return SimpleNamespace(source=self.event('parent','plain').source,session_key='session:chat',session_id='session',
            run_generation=1,_interrupt_depth=0,history=[],_status_thread_metadata={},context_prompt='',result_holder=[None])

    async def drain(self):
        result={'final_response':'parent','messages':[]};ctx=self.turn_ctx()
        event,text=await self.runner._run_agent_drain_pending(result,self.runner.adapter,ctx.source,ctx.session_key)
        return await self.runner._run_agent_queued_followup(ctx,self.runner.adapter,text,event,'parent',result,None)

    def test_idle_postauth_terminal_never_enters_agent(self):
        event=self.event()
        result=asyncio.run(self.runner._handle_message(event))
        self.assertIn('completed',result)
        self.assertEqual(len(self.cases()),1);self.assertEqual(len(self.effects),1);self.assertEqual(self.agent_calls,[])
        self.assertLess(self.trace.index(('auth','one')),self.trace.index(('broker','one')))
        self.assertEqual(self.effects[0][2],dict(sender='owner',chat='chat',profile='secretary-school',event_id='one',text=event.text))
        read=self.event('read','student case read admin '+self.cases()[0]['case_id'])
        self.assertIn('completed',asyncio.run(self.runner._handle_message(read)));self.assertEqual(len(self.effects),2)

    def test_unauthorized_bot_pause_drain_refuse_before_effect(self):
        for kind in ('user','bot','pause','drain','external'):
            with self.subTest(kind=kind):
                self.runner.authorized=kind!='user';self.runner.bot_allowed=kind!='bot'
                self.pause='paused' if kind=='pause' else None
                self.runner._draining=kind=='drain';self.runner._external_drain_active=kind=='external'
                asyncio.run(self.runner._handle_message(self.event(kind)))
                self.assertEqual(self.effects,[]);self.assertEqual(self.cases(),[]);self.assertEqual(self.agent_calls,[])

    def test_barrier_orders_plain_command_plain_and_two_commands(self):
        events=[self.event('a','plain-before'),self.event('b'),self.event('c','plain-after'),self.event('d')]
        async def run():
            for event in events:await self.feishu_adapter._dispatch_inbound_event(event)
            await self.feishu_adapter._flush_text_batch_now('session:chat')
            for task in self.feishu_adapter._pending_text_batch_tasks.values():task.cancel()
        asyncio.run(run())
        self.assertEqual([entry[0] for entry in self.arrivals],events)
        self.assertEqual([(e.text,e.message_id,e.source.message_id) for e in events],[(entry[1],entry[2],entry[3]) for entry in self.arrivals])
        self.assertEqual([entry[2]['event_id'] for entry in self.effects],['b','d'])

    def test_timer_barrier_race_preserves_every_original_event(self):
        plain=self.event('plain','plain');student=self.event('student')
        async def run():
            popped=asyncio.Event();release=asyncio.Event();original=self.feishu_adapter._handle_message_with_guards
            async def blocked(event):
                if event is plain:popped.set();await release.wait()
                return await original(event)
            self.feishu_adapter._handle_message_with_guards=blocked
            self.feishu_adapter._text_batch_delay_seconds=0
            await self.feishu_adapter._dispatch_inbound_event(plain)
            await asyncio.wait_for(popped.wait(),1)
            barrier=asyncio.create_task(self.feishu_adapter._dispatch_inbound_event(student))
            await asyncio.sleep(0.01);self.assertEqual(self.effects,[])
            release.set();await asyncio.wait_for(barrier,3)
        asyncio.run(run())
        self.assertEqual([entry[0] for entry in self.arrivals],[plain,student])

    def test_ordinary_batching_unchanged_and_slash_not_authorized(self):
        a=self.event('a','hello');b=self.event('b','world')
        async def run():
            await self.feishu_adapter._dispatch_inbound_event(a);await self.feishu_adapter._dispatch_inbound_event(b)
            await self.feishu_adapter._flush_text_batch_now('session:chat')
            for task in self.feishu_adapter._pending_text_batch_tasks.values():task.cancel()
        asyncio.run(run());self.assertEqual(a.text,'hello\nworld');self.assertEqual(a.message_id,'b')
        self.assertEqual(asyncio.run(self.runner._handle_message(self.event('slash','/student deadline school task'))),'native-unknown-slash')
        self.assertEqual(self.effects,[])

    def test_fifo_readmission_terminal_each_original_binding(self):
        self.runner.running=True;first=self.event('first');second=self.event('second')
        async def run():
            await self.runner._handle_message(first);await self.runner._handle_message(second)
            self.assertEqual(self.effects,[])
            self.context.set_session_vars(platform='feishu',profile='school',chat_id='parent',user_id='parent',message_id='parent')
            before=self.context._VAR_MAP['HERMES_SESSION_MESSAGE_ID'].get()
            await self.drain()
            self.assertEqual(self.context._VAR_MAP['HERMES_SESSION_MESSAGE_ID'].get(),before)
        asyncio.run(run())
        self.assertEqual([item[2]['event_id'] for item in self.effects],['first','second'])
        self.assertEqual(len(self.cases()),2);self.assertEqual(self.agent_calls,[])
        self.assertEqual(len([x for x in self.trace if x==('parent-delivery',)]),1)
        self.assertEqual([x['reply_to'] for x in self.sent],['first','second'])

    def test_fifo_student_then_ordinary_uses_unchanged_followup_once(self):
        self.runner.running=True;student=self.event();ordinary=self.event('ordinary','ordinary')
        async def run():
            await self.runner._handle_message(student)
            self.runner._queue_or_replace_pending_event('session:chat',ordinary)
            await self.drain()
        asyncio.run(run())
        self.assertEqual(len(self.cases()),1);self.assertEqual(len(self.agent_calls),1)
        self.assertEqual(self.agent_calls[0]['message'],'ordinary')
        self.assertEqual(self.agent_calls[0]['inbound_message_id'],'ordinary')
        self.assertEqual(len([x for x in self.trace if x==('parent-delivery',)]),1)

    def test_queued_readmission_refuses_changed_identity_or_auth(self):
        async def run():
            self.runner.running=True;event=self.event();await self.runner._handle_message(event)
            self.runner.authorized=False;await self.drain()
        asyncio.run(run());self.assertEqual(self.effects,[]);self.assertEqual(self.cases(),[])

    def test_current_principal_profile_event_text_and_context_must_match(self):
        for kind in ('owner','chat','profile','source-id','text','context','expired','marker'):
            self.plugin._events.clear();self.plugin._results.clear()
            event=self.event(kind)
            async def run():
                self.runner.running=True
                await self.runner._handle_message(event)
                if kind=='owner':event.source.user_id='other'
                if kind=='chat':event.source.chat_id='other'
                if kind=='profile':event.source._identity=self.identity.RoutingIdentity('school','other',self.root,self.root,multiplexed=False)
                if kind=='source-id':event.source.message_id='wrong'
                if kind=='text':event.text='student case create admin {"kind":"v","subject":"Other"}'
                if kind=='context':
                    original=self.runner._set_session_env
                    def stale(ctx):
                        tokens=original(ctx);self.context._VAR_MAP['HERMES_SESSION_MESSAGE_ID'].set('stale');return tokens
                    with patch.object(self.runner,'_set_session_env',stale):await self.drain()
                    return
                if kind=='expired':
                    # Expiry/current-registry rejection is checked after native readmission,
                    # not fabricated as a positive terminal callback invocation.
                    original=self.plugin._register_student_event
                    def expire(current,record):
                        original(current,record)
                        key=self.plugin._event_key(record)
                        self.plugin._events[key]=(0,self.plugin._events[key][1])
                    with patch.object(self.plugin,'_register_student_event',expire):await self.drain()
                    return
                if kind=='marker':event.allow_gateway_control=False
                await self.drain()
            with self.subTest(kind=kind):
                asyncio.run(run());self.assertEqual(self.effects,[]);self.assertEqual(self.agent_calls,[])
            self.runner.adapter._pending_messages.clear();self.runner.state.conversation.queued_events.clear()

    def test_setup_steer_redirect_drain_capacity_media_refuse(self):
        for kind in ('setup','steer','interrupt','drain','capacity','media','control','internal'):
            self.runner.running=True;self.runner.mode='queue';self.runner._draining=False
            self.runner.state.turn.agent=object();self.runner.state.conversation.queued_events.clear();self.runner.adapter._pending_messages.clear()
            event=self.event(kind)
            if kind=='setup':self.runner.state.turn.agent=self.modules['gateway.run']._AGENT_PENDING_SENTINEL
            if kind in ('steer','interrupt'):self.runner.mode=kind
            if kind=='drain':self.runner._draining=True
            if kind=='capacity':self.runner._BUSY_QUEUE_MAX_PENDING=0
            else:self.runner._BUSY_QUEUE_MAX_PENDING=32
            if kind=='media':event.media_urls=['not-a-real-file'];event.media_types=['image/png']
            if kind=='control':event.allow_gateway_control=False
            if kind=='internal':event.internal=True
            with self.subTest(kind=kind):
                result=asyncio.run(self.runner._handle_message(event))
                self.assertIn('refused',result);self.assertEqual(self.effects,[])

    def test_student_photo_head_and_setup_never_coalesce(self):
        student=self.event();photo=self.event('photo','photo',message_type=self.Type.PHOTO)
        self.runner._queue_or_replace_pending_event('session:chat',student)
        self.runner._queue_or_replace_pending_event('session:chat',photo)
        self.assertIs(self.runner.adapter._pending_messages['session:chat'],student)
        self.assertEqual(self.runner.state.conversation.queued_events,[photo]);self.assertEqual(student.text,self.event().text)
        self.runner._hm_merge_pending_for_source(photo.source,'session:chat',photo,merge_text=True)
        self.assertIs(self.runner.adapter._pending_messages['session:chat'],student)

    def test_unknown_lost_response_duplicate_conflict_never_retry(self):
        from adapters.secretary_school.broker import BrokerClient
        actual=BrokerClient.call
        async def lost(client,*args):await actual(client,*args);raise OSError('private-diagnostic')
        event=self.event()
        with patch.object(BrokerClient,'call',lost):
            self.assertIn('unknown',asyncio.run(self.runner._handle_message(event)))
        self.assertEqual(len(self.cases()),1)
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(event)))
        self.assertEqual(len(self.effects),1)
        conflict=self.event(text='student case create admin {"kind":"visa","subject":"Other"}')
        asyncio.run(self.runner._handle_message(conflict));self.assertEqual(len(self.effects),1)
        self.assertNotIn('private-diagnostic',str(self.plugin._results))

    def test_timeout_after_claim_retains_unknown_and_no_late_success(self):
        from adapters.secretary_school.broker import BrokerClient
        actual=BrokerClient.call
        async def late(client,*args):
            await actual(client,*args)
            await asyncio.sleep(4)
        started=time.monotonic()
        with patch.object(BrokerClient,'call',late):
            self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        self.assertLess(time.monotonic()-started,3.2)
        self.assertEqual(len(self.effects),1);self.assertEqual(len(self.cases()),1)
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        self.assertEqual(len(self.effects),1)

    def test_concurrent_duplicate_freezes_unknown_cell_before_late_receipt(self):
        from adapters.secretary_school.broker import BrokerClient
        actual=BrokerClient.call
        async def run():
            sent=asyncio.Event();release=asyncio.Event()
            async def delayed(client,*args):
                receipt=await actual(client,*args);sent.set();await release.wait();return receipt
            with patch.object(BrokerClient,'call',delayed):
                first=asyncio.create_task(self.runner._handle_message(self.event()))
                await sent.wait()
                duplicate=await self.runner._handle_message(self.event())
                self.assertIn('unknown',duplicate)
                release.set();self.assertIn('unknown',await first)
            self.assertIn('unknown',await self.runner._handle_message(self.event()))
        asyncio.run(run());self.assertEqual(len(self.effects),1);self.assertEqual(len(self.cases()),1)

    def test_malformed_broker_wire_is_unknown_and_expiry_cannot_resend(self):
        calls=[]
        async def malformed(*args):calls.append(args);return {'status':'ok'}
        self.broker.call=malformed
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        key=('owner','chat','secretary-school','one')
        expiry,record=self.plugin._events[key];self.plugin._events[key]=(0,record)
        self.plugin.pre_gateway_dispatch(event=self.event('ordinary','plain'))
        self.assertIn(key,self.plugin._results)
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        self.assertEqual(len(calls),1);self.assertEqual(self.cases(),[])

    def test_actual_broker_unavailable_is_unknown_after_claim(self):
        self.broker.student=None
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        self.assertEqual(len(self.effects),1);self.assertEqual(self.cases(),[])

    def test_actual_socket_timeout_can_precede_late_core_effect_without_resend(self):
        original=self.broker.call;done=threading.Event()
        async def late(*args):
            await asyncio.sleep(2.8)
            result=await original(*args);done.set();return result
        self.broker.call=late
        errors=[]
        # Presentation fixture records expected disconnect diagnostics without private tracebacks.
        self.server.server.handle_error=lambda *args:errors.append('late_response_disconnected')
        started=time.monotonic()
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        self.assertLess(time.monotonic()-started,2.7)
        self.assertEqual(self.cases(),[])
        self.assertTrue(done.wait(3),'actual late Core effect did not complete')
        self.assertEqual(len(self.cases()),1)
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event())))
        self.assertEqual(len(self.effects),1)

    def test_invalid_terminal_type_operation_and_binding_refuse(self):
        original=self.hooks['pre_command'][0]
        for result in ({'status':'ok'},None):
            async def arbitrary(**kwargs):return result
            arbitrary.__module__=original.__module__
            self.hooks['pre_command']=[arbitrary]
            self.assertIn('refused',asyncio.run(self.runner._handle_message(self.event(str(result)))))
        self.hooks['pre_command']=[original,original]
        self.assertIn('refused',asyncio.run(self.runner._handle_message(self.event('duplicate-callback'))))
        self.assertEqual(self.effects,[])

    def test_invalid_typed_operation_binding_or_receipt_never_infers_success(self):
        actual=self.plugin._student_terminal
        for kind in ('type','operation','binding','receipt'):
            async def corrupted(event):
                outcome=await actual(event)
                if kind=='type':return {'status':'ok'}
                if kind=='operation':return dataclasses.replace(outcome,operation='read_admin_case')
                if kind=='binding':return dataclasses.replace(outcome,event_binding=('other',))
                return dataclasses.replace(outcome,receipt={'applied':True})
            event=self.event(kind)
            with patch.object(self.plugin,'_student_terminal',corrupted):
                self.assertIn('unknown',asyncio.run(self.runner._handle_message(event)))
            # The native session latch intentionally blocks later new effects after UNKNOWN.
            self.assertIn('unknown',asyncio.run(self.runner._handle_message(event)))
            self.runner._student_unknown_sessions.clear()
        self.assertEqual(len(self.effects),4);self.assertEqual(len(self.cases()),4);self.assertEqual(self.agent_calls,[])

    def test_missing_callback_malformed_command_and_current_grant_refuse(self):
        original=self.hooks['pre_command'];self.hooks['pre_command']=[]
        self.assertIn('refused',asyncio.run(self.runner._handle_message(self.event('missing'))))
        self.hooks['pre_command']=original
        self.assertIn('refused',asyncio.run(self.runner._handle_message(self.event('bad','student admin execute admin {}'))))
        self.config['admin_grants']['admin']['operations']=[]
        self.core.services.student_admin.student_pack['admin_grants']['admin']['operations']=[]
        # Core ServiceRejected is normalized by the existing port to unavailable.
        # Native must stay UNKNOWN after claim even though this fixture proves no write.
        self.assertIn('unknown',asyncio.run(self.runner._handle_message(self.event('grant'))))
        self.runner._student_unknown_sessions.clear()  # independent test-only admission control
        self.assembly.admin['admin'].grant['operations']=[]
        self.assertIn('refused',asyncio.run(self.runner._handle_message(self.event('adapter-grant'))))
        self.assertEqual(self.cases(),[]);self.assertEqual(self.agent_calls,[])

    def test_student_pending_head_is_not_sent_as_agent_interrupt(self):
        event=self.event();self.runner.adapter._pending_messages['session:chat']=event
        agent=SimpleNamespace(interrupt=lambda text:self.fail('Student injected as an interrupt'))
        asyncio.run(self.runner._run_agent_fire_pending_interrupt(self.runner.adapter,agent,event.source,'session:chat',
            asyncio.Event(),[None],log_context='fixture',log=lambda:None))
        self.assertIs(self.runner.adapter._pending_messages['session:chat'],event)

    def test_student_pending_string_without_original_event_refuses(self):
        result=asyncio.run(self.runner._run_agent_queued_followup(self.turn_ctx(),self.runner.adapter,
            self.event().text,None,'parent',{'final_response':'parent','messages':[]},None))
        self.assertEqual(result['_student_terminal_state'],'refused')
        self.assertEqual(self.agent_calls,[]);self.assertEqual(self.effects,[])

    def test_legacy_pre_llm_student_path_cannot_execute(self):
        event=self.event();self.plugin.pre_gateway_dispatch(event=event)
        self.context.set_session_vars(platform='feishu',profile='school',chat_id='chat',user_id='owner',message_id='one')
        self.plugin.pre_llm_call();self.assertEqual(self.effects,[]);self.assertEqual(self.cases(),[])

    def test_learning_context_and_research_policy_remain_unchanged(self):
        event=self.event('learning','准备发布技能：meeting-brief 1 school')
        async def admit():await self.runner._hm_admit_event(event)
        asyncio.run(admit())
        self.context.set_session_vars(platform='feishu',profile='school',chat_id='chat',user_id='owner',message_id='learning')
        result=self.plugin.pre_llm_call();self.assertIn('failed',result['context'])
        self.plugin.pre_llm_call();self.assertEqual(len(self.effects),1)
        self.assertEqual(self.effects[0][0],'stage_school_skill')
        self.assertIsNone(self.plugin.pre_tool_call(tool_name='web_search',args={'query':'fixture'}))
        self.assertEqual(self.plugin.pre_tool_call(tool_name='shell',args={})['action'],'block')

    def test_unknown_ordered_drain_retains_later_originals(self):
        from adapters.secretary_school.broker import BrokerClient
        async def unknown(*args):raise TimeoutError('lost')
        self.runner.running=True;events=[self.event('first'),self.event('plain','ordinary'),self.event('later')]
        async def run():
            for event in events:
                if event.text.startswith('student '):await self.runner._handle_message(event)
            # Put an ordinary original between two Student entries using the native FIFO, not reconstructed text.
            self.runner.adapter._pending_messages['session:chat']=events[0]
            self.runner.state.conversation.queued_events[:]=events[1:]
            with patch.object(BrokerClient,'call',unknown):await self.drain()
        asyncio.run(run())
        self.assertIs(self.runner.adapter._pending_messages['session:chat'],events[1])
        self.assertEqual(self.runner.state.conversation.queued_events,[events[2]])
        self.assertEqual(self.agent_calls,[])
        self.assertIn('refused',asyncio.run(self.runner._handle_message(self.event('new'))))

    def test_plaintext_stop_and_other_slash_controls(self):
        self.assertEqual(asyncio.run(self.runner._handle_message(self.event('stop','/stop'))),'native-stop')
        self.assertEqual(asyncio.run(self.runner._handle_message(self.event('help','/help'))),'native-unknown-slash')
        self.assertEqual(self.effects,[])

    def test_actual_stop_v3_observer_and_student_terminal_compose(self):
        stop=load(HERE/'patch_hermes_school_stop.py','student_stop_reference')
        composed=self.patcher.patched_source(TARGETS[1],stop.patched_source((PIN/TARGETS[1]).read_text()))
        self.assertEqual(stop.patched_source(self.sources[TARGETS[1]]),composed)
        cls=selected(composed,'GatewayInboundMixin',{'_handle_message'},self.native_root/TARGETS[1],dict(self.namespace))
        from types import MethodType
        self.runner._handle_message=MethodType(cls._handle_message,self.runner)
        token=threading.Event();self.broker._tokens[token]='fixture'
        self.assertEqual(asyncio.run(self.runner._handle_message(self.event('stop','/stop'))),'native-stop')
        self.assertTrue(token.is_set());self.assertEqual(self.effects[0][0],'cancel_school_turn')
        self.assertIn('completed',asyncio.run(self.runner._handle_message(self.event('student'))))
        self.assertEqual(len(self.cases()),1);self.assertEqual(self.agent_calls,[])

    def copied_pin(self):
        root=self.root/('native-'+str(len(list(self.root.glob('native-*')))))
        for relative in TARGETS:
            target=root/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(PIN/relative,target)
        return root

    def test_installer_pin_drift_partial_idempotence_and_rollback(self):
        self.assertIsNotNone(self.patcher,'repository-managed installer missing')
        root=self.copied_pin();original={name:(root/name).read_bytes() for name in TARGETS}
        self.patcher.install(root,check=True);self.assertEqual(original,{name:(root/name).read_bytes() for name in TARGETS})
        self.patcher.install(root);installed={name:(root/name).read_bytes() for name in TARGETS}
        self.patcher.install(root);self.assertEqual(installed,{name:(root/name).read_bytes() for name in TARGETS})
        self.patcher.rollback(root);self.assertEqual(original,{name:(root/name).read_bytes() for name in TARGETS})
        (root/TARGETS[3]).write_text((root/TARGETS[3]).read_text()+'\n# drift\n')
        with self.assertRaises(ValueError):self.patcher.install(root)
        self.assertEqual((root/TARGETS[0]).read_bytes(),original[TARGETS[0]])

    def test_installer_rollback_refuses_current_or_backup_drift(self):
        root=self.copied_pin();self.patcher.install(root)
        before={name:(root/name).read_bytes() for name in TARGETS}
        path=root/TARGETS[3];path.write_bytes(before[TARGETS[3]]+b'\n# drift\n')
        with self.assertRaises(ValueError):self.patcher.rollback(root)
        self.assertEqual((root/TARGETS[0]).read_bytes(),before[TARGETS[0]])
        path.write_bytes(before[TARGETS[3]])
        backup=root/self.patcher.BACKUP/TARGETS[0];backup.write_bytes(backup.read_bytes()+b'\n# drift\n')
        with self.assertRaises(ValueError):self.patcher.rollback(root)
        self.assertEqual((root/TARGETS[0]).read_bytes(),before[TARGETS[0]])

    def test_installer_cli_check_writes_nothing_and_symlinks_refuse(self):
        root=self.copied_pin()
        before={str(path.relative_to(root)):path.read_bytes() for path in root.rglob('*') if path.is_file()}
        result=subprocess.run([sys.executable,'-B',str(HERE/'patch_hermes_student_identity.py'),str(root),'--check'],
            stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('activation HOLD',result.stdout)
        after={str(path.relative_to(root)):path.read_bytes() for path in root.rglob('*') if path.is_file()}
        self.assertEqual(after,before)
        path=root/TARGETS[3];path.unlink();path.symlink_to(PIN/TARGETS[3])
        with self.assertRaises(ValueError):self.patcher.install(root,check=True)
        self.assertEqual((root/TARGETS[0]).read_bytes(),before[TARGETS[0]])

    def test_installer_all_targets_prevalidated_partial_failure_hold(self):
        self.assertIsNotNone(self.patcher)
        root=self.copied_pin();original={name:(root/name).read_bytes() for name in TARGETS}
        actual=self.patcher._replace
        writes=[]
        def fail(path,data):
            writes.append(path)
            if len(writes)==2:raise OSError('fixture replacement failure')
            actual(path,data)
        with patch.object(self.patcher,'_replace',fail),self.assertRaisesRegex(RuntimeError,'activation_HOLD'):
            self.patcher.install(root)
        with self.assertRaises(ValueError):self.patcher.install(root)
        self.patcher.rollback(root);self.assertEqual(original,{name:(root/name).read_bytes() for name in TARGETS})

    def test_installer_stop_v3_composition_and_unknown_patch_refusal(self):
        self.assertIsNotNone(self.patcher)
        stop=load(HERE/'patch_hermes_school_stop.py','student_stop_reference')
        source=(PIN/TARGETS[1]).read_text();composed=stop.patched_source(source)
        patched=self.patcher.patched_source(TARGETS[1],composed)
        self.assertEqual(patched.count(stop.BLOCK),1)
        self.assertEqual(self.patcher.patched_source(TARGETS[1],patched),patched)
        with self.assertRaises(ValueError):self.patcher.patched_source(TARGETS[1],patched.replace('student-identity-v1','student-identity-v99'))
        root=self.copied_pin();(root/TARGETS[0]).write_text(self.patcher.patched_source(TARGETS[0],(root/TARGETS[0]).read_text()))
        with self.assertRaises(ValueError):self.patcher.install(root,check=True)


if __name__=='__main__':unittest.main()
