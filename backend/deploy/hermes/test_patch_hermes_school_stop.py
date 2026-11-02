"""Offline production-source pipeline + real local AF_UNIX broker tests.

HERMES_STOP_SOURCE_FILE must name the exact read-only production run_inbound.py.
Hermes command registry/dependencies come from HERMES_SOURCE_ROOT. We compile the
selected native methods unchanged from that source; surrounding gateway services
and native stop handlers are fixtures. No installed source or real account runs.
"""
import ast
import asyncio
from contextlib import suppress
import dataclasses
import importlib.util
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
spec = importlib.util.spec_from_file_location('school_stop_patcher', HERE/'patch_hermes_school_stop.py')
patcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patcher)


class SchoolStopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source_path = Path(os.environ['HERMES_STOP_SOURCE_FILE'])
        cls.deployed_source = cls.source_path.read_text(encoding='utf-8')
        cls.source = cls.deployed_source
        for block in (patcher.BLOCK, patcher.V3_BLOCK, patcher.V2_BLOCK):
            cls.source = cls.source.replace(patcher.ANCHOR + block, patcher.ANCHOR, 1)
        sys.path.insert(0, os.environ['HERMES_SOURCE_ROOT'])
        from gateway.config import Platform
        from gateway.platforms.base import MessageType
        from hermes_cli.commands import resolve_command
        cls.platform, cls.message_type = Platform, MessageType
        if resolve_command('stop').name != 'stop':
            raise AssertionError('native stop registry missing')
        source_tree = ast.parse(patcher.patched_source(cls.source))
        native = next(n for n in source_tree.body if isinstance(n, ast.ClassDef) and n.name=='GatewayInboundMixin')
        names = {'_hm_admit_event', '_hm_pre_gateway_dispatch_hook', '_handle_message',
                 '_hm_busy_slash_or_photo', '_hm_handle_running_session_message',
                 '_hm_resolve_command', '_hm_command_hooks', '_hm_dispatch_idle_commands',
                 '_hm_dispatch_canonical_command'}
        native.body = [n for n in native.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
        namespace = dict(asyncio=asyncio, suppress=suppress, dataclasses=dataclasses,
                         Platform=Platform, MessageType=MessageType, logger=logging.getLogger('school-stop-test'))
        module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), native], type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), str(cls.source_path), 'exec'), namespace)
        cls.native = namespace['GatewayInboundMixin']

    def setUp(self):
        spec = importlib.util.spec_from_file_location('school_stop_plugin', HERE/'plugins/school_ingress/__init__.py')
        self.plugin = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.plugin
        spec.loader.exec_module(self.plugin)
        self.default_plugin = None
        from adapters.secretary_school.tests import test_runtime
        # Existing isolated Core/SchoolBroker fixture; no provider calls for cancel.
        test_runtime.RuntimeTests.setUp(self)
        from adapters.secretary_school.broker import BrokerServer
        self.server = BrokerServer(self.root/'stop.sock', self.broker, school_uid=os.geteuid())
        self.server.start(); self.addCleanup(self.server.stop)
        self.trace = []
        self.cancel_count = 0
        self.token = threading.Event()
        self.broker._tokens[self.token] = 'isolated-enrollment'
        original = self.broker.cancel
        def cancel(*args):
            self.cancel_count += 1; self.trace.append('broker-cancel'); original(*args)
        self.broker.cancel = cancel
        config = dict(SCHOOL_OWNER_ID='owner', SCHOOL_CHAT_ID='chat', SCHOOL_BROKER_SOCKET=str(self.root/'stop.sock'))
        self.binding_patch = patch.object(self.plugin, 'binding', return_value=config)
        self.binding_patch.start(); self.addCleanup(self.binding_patch.stop)
        self.signer_patch = patch.object(self.plugin, 'signer', return_value=self.signer)
        self.signer_patch.start(); self.addCleanup(self.signer_patch.stop)
        run = ModuleType('gateway.run')
        run._AGENT_PENDING_SENTINEL = object()
        run._is_slack_ignored_channel = lambda *args: False
        lifecycle = ModuleType('hermes_cli.lifecycle')
        async def invoke(name, **kwargs):
            if name == 'pre_gateway_dispatch':
                if self.default_plugin is not None and kwargs['event'].source.profile=='default':
                    return [None]  # default's own PluginManager has no school ingress hook
                return [self.plugin.pre_gateway_dispatch(**kwargs)]
            if name == 'pre_command':
                self.trace.append('trusted-observer')
                results=[await self.plugin.pre_command(**kwargs)]
                if self.default_plugin is not None:results.append(await self.default_plugin.pre_command(**kwargs))
                return results
            raise AssertionError(name)
        lifecycle.ainvoke_hook = invoke
        modules = patch.dict(sys.modules, {'gateway.run':run, 'hermes_cli.lifecycle':lifecycle})
        modules.start(); self.addCleanup(modules.stop)
        # Idle native observer has no trusted event; cannot cancel a second time.
        # The actual helper executes synchronously inside an event loop; use its
        # no-private-kwargs delivery contract without nesting asyncio.run.
        normal_hook = patch('hermes_cli.plugins.fire_pre_command_hook', side_effect=lambda **kw: self.trace.append('idle-observer'))
        normal_hook.start(); self.addCleanup(normal_hook.stop)

    def native_event(self, **changes):
        source = SimpleNamespace(profile='school', platform=self.platform.FEISHU, user_id='owner',
                                 chat_id='chat', chat_type='group', user_name='fixture')
        event = SimpleNamespace(source=source, message_id='stop-1', text='/stop', media_urls=[],
                                internal=False, allow_gateway_control=True, message_type=self.message_type.TEXT)
        event.get_command = lambda: 'stop'
        event.get_command_args = lambda: ''
        for key, value in changes.items():
            if hasattr(source,key):setattr(source,key,value)
            else:setattr(event,key,value)
        from gateway.session_identity import RoutingIdentity
        source._identity=RoutingIdentity(source.profile,source.profile,self.root,self.root,multiplexed=False)
        return event

    def runner(self, *, busy, authorized=True, denied=None):
        runner = self.native()
        runner.config = SimpleNamespace(multiplex_profiles=False)
        runner._scale_to_zero_note_real_inbound = lambda: None
        def authorize(source):
            self.trace.append('native-auth'); return authorized
        runner._is_user_authorized_for_source = authorize
        runner._admit_bot_message_for_source = lambda source: True
        runner._hm_estop_gate = lambda *args: None
        runner._session_key_for_source = lambda source: 'school-fixture'
        async def no_reply(*args):return None
        runner._hm_pending_reply_intercepts = no_reply
        runner._hm_evict_idle_stale_agent = lambda *args: None
        runner._hm_evict_reaped_agent = lambda *args: None
        runner._is_session_running = lambda *args: busy
        runner._check_slash_access = lambda *args: denied
        async def consume(*args):
            self.trace.append('native-busy' if busy else 'native-idle'); return 'native-stop'
        runner._dispatch_busy_slash_command = consume
        runner._gateway_plain_command_handlers = lambda: {'stop':consume}
        runner._gateway_idle_command_handlers = lambda: {}
        runner._HM_CANONICAL_COMMANDS = frozenset()
        async def collect(*args):return []
        runner.hooks = SimpleNamespace(emit_collect=collect)
        return runner

    def test_patch_compiles_and_is_idempotent(self):
        patched = patcher.patched_source(self.source)
        self.assertEqual(patcher.patched_source(self.deployed_source),patched)
        self.assertEqual(patcher.patched_source(patched),patched)
        self.assertEqual(patched.count(patcher.MARKER),1)
        self.assertNotEqual(patched,self.source)
        legacy=self.source.replace(patcher.ANCHOR,patcher.ANCHOR+patcher.LEGACY_BLOCK,1)
        self.assertEqual(patcher.patched_source(legacy),patched)
        self.assertNotIn(patcher.LEGACY_MARKER,patched)

    def test_anchor_or_partial_patch_drift_is_rejected(self):
        for old,new in ((patcher.ANCHOR,patcher.ANCHOR.replace('_admitted','_changed')),
                        ('if not self._is_user_authorized_for_source(source):','if True:'),
                        ('self._check_slash_access(source, _cmd_def_inner.name)','None'),
                        ('self._check_slash_access(source, canonical)','None')):
            with self.subTest(anchor=old), self.assertRaises(ValueError):
                patcher.patched_source(self.source.replace(old,new))
        with self.assertRaises(ValueError):
            patcher.patched_source(patcher.patched_source(self.source).replace('timeout=2.5','timeout=25'))
        with self.assertRaises(ValueError):
            patcher.patched_source(self.source.replace(patcher.ANCHOR,patcher.ANCHOR+patcher.LEGACY_BLOCK,1).replace('timeout=2.5','timeout=25'))

    def test_cli_writes_only_disposable_copy_and_check_does_not_write(self):
        private = HERE/'plugins/school_ingress/tests'
        with tempfile.TemporaryDirectory(dir=private) as temp:
            root = Path(temp); (root/'gateway').mkdir()
            target = root/'gateway/run_inbound.py'; target.write_text(self.source); target.chmod(0o640)
            for check in (True,False,False):
                result = subprocess.run([sys.executable,'-B',str(HERE/'patch_hermes_school_stop.py'),str(root)] + (['--check'] if check else []), capture_output=True,text=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertEqual(target.read_text(), self.source if check else patcher.patched_source(self.source))
                self.assertEqual(target.stat().st_mode & 0o777,0o640)

    def test_native_busy_and_idle_cancel_once_after_auth_before_consumption(self):
        for busy in (True,False):
            with self.subTest(busy=busy):
                self.plugin._events.clear(); self.plugin._results.clear()
                self.trace.clear(); self.cancel_count=0; self.token.clear()
                runner=self.runner(busy=busy); event=self.native_event()
                self.assertEqual(asyncio.run(runner._handle_message(event)),'native-stop')
                self.assertTrue(self.token.is_set()); self.assertEqual(self.cancel_count,1)
                self.assertLess(self.trace.index('native-auth'),self.trace.index('broker-cancel'))
                self.assertLess(self.trace.index('broker-cancel'),self.trace.index('native-busy' if busy else 'native-idle'))
                self.assertEqual(asyncio.run(runner._handle_message(event)),'native-stop')
                self.assertEqual(self.cancel_count,1)

    def test_native_unauthorized_or_slash_denied_never_cancel(self):
        for busy in (True,False):
            for authorized,denied in ((False,None),(True,'slash-denied')):
                with self.subTest(busy=busy,authorized=authorized):
                    self.plugin._events.clear(); self.plugin._results.clear()
                    result=asyncio.run(self.runner(busy=busy,authorized=authorized,denied=denied)._handle_message(self.native_event()))
                    self.assertEqual(result,None if not authorized else denied)
                    self.assertFalse(self.token.is_set()); self.assertEqual(self.cancel_count,0)

    def test_wrong_identity_internal_and_no_control_never_cancel(self):
        for changes in ({'user_id':'other'},{'chat_id':'other'},{'profile':'default'},
                        {'platform':self.platform.TELEGRAM},{'message_id':''},{'internal':True},
                        {'allow_gateway_control':False},{'text':'/stop extra'}):
            for busy in (True,False):
                with self.subTest(changes=changes,busy=busy):
                    self.plugin._events.clear(); self.plugin._results.clear()
                    asyncio.run(self.runner(busy=busy)._handle_message(self.native_event(**changes)))
                    self.assertEqual(self.cancel_count,0); self.assertFalse(self.token.is_set())

    def test_missing_admission_marker_normal_idle_hook_and_missing_record_do_not_cancel(self):
        event=self.native_event()
        self.plugin.pre_gateway_dispatch(event=event)
        for kw in ({},dict(surface='gateway',command='stop'),
                   dict(surface='gateway',command='stop',native_stop_event=event,native_stop_admitted=1)):
            asyncio.run(self.plugin.pre_command(**kw))
        self.plugin._events.clear()
        asyncio.run(self.plugin.pre_command(surface='gateway',command='stop',native_stop_event=event,native_stop_admitted=True))
        self.assertEqual(self.cancel_count,0)

    def test_concurrent_duplicate_and_lost_response_never_retry(self):
        runner=self.runner(busy=True); event=self.native_event()
        async def duplicate():
            return await asyncio.gather(runner._handle_message(event),runner._handle_message(event))
        self.assertEqual(asyncio.run(duplicate()),['native-stop','native-stop'])
        self.assertEqual(self.cancel_count,1)
        self.plugin._events.clear(); self.plugin._results.clear()
        event.message_id='stop-lost'
        from adapters.secretary_school.broker import BrokerClient
        original=BrokerClient.call
        async def lose(client,*args):
            await original(client,*args); raise OSError('private-diagnostic')
        with patch.object(BrokerClient,'call',lose):
            asyncio.run(runner._handle_message(event)); asyncio.run(runner._handle_message(event))
        self.assertEqual(self.cancel_count,2)
        self.assertNotIn('private-diagnostic',str(self.plugin._results))

    def test_native_bot_admission_refusal_never_cancel(self):
        for busy in (True,False):
            runner=self.runner(busy=busy)
            runner._admit_bot_message_for_source=lambda source:False
            self.assertIsNone(asyncio.run(runner._handle_message(self.native_event())))
        self.assertEqual(self.cancel_count,0)

    def test_slow_broker_observer_times_out_and_native_stop_still_runs(self):
        from adapters.secretary_school.broker import BrokerClient
        async def slow(*args):await asyncio.sleep(30)
        runner=self.runner(busy=True);event=self.native_event()
        with patch.object(BrokerClient,'call',slow):
            self.assertEqual(asyncio.run(runner._handle_message(event)),'native-stop')
            self.assertEqual(asyncio.run(runner._handle_message(event)),'native-stop')
        self.assertEqual(self.cancel_count,0)
        self.assertEqual(next(iter(self.plugin._results.values()))['status'],'unknown')

    def default_runtime(self, *, busy=True, authorized=True, denied=None):
        from assisthub_core.server import CoreServer
        from assisthub_core.core_protocol import CoreClient
        from adapters.p34_host.ingress import IngressBridge
        spec=importlib.util.spec_from_file_location('default_native_stop',HERE/'plugins/default_ingress/__init__.py')
        self.default_plugin=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.default_plugin)
        core=CoreServer(self.root/'p34.db',self.root/'p34-blobs',self.root/'p34.sock',
            service_scopes={'default':{'owner':'owner','profile':'default','chat':'chat'}},p34_key=b'x'*32)
        core.start();self.addCleanup(core.stop);self.default_core=core
        self.default_bridge=IngressBridge(CoreClient(self.root/'p34.sock',timeout=2),
            identity={'owner':'owner','profile':'default','chat':'chat','scope':'default'},key=b'x'*32,state_dir=self.root/'p34-ingress')
        binding=patch.object(self.default_plugin,'bridge',side_effect=lambda **kwargs:self.default_bridge)
        binding.start();self.addCleanup(binding.stop)
        self.default_cancel_count=0
        original=self.default_bridge.cancel
        def cancel(who):
            self.default_cancel_count+=1;self.trace.append('p34-cancel');return original(who)
        self.default_bridge.cancel=cancel
        active=self.native_event(profile='default',message_id='p34-active',text='research this public project')
        self.register_default(active)
        runner=self.runner(busy=busy,authorized=authorized,denied=denied)
        def session_key(source):
            return (source.profile,source.platform.value,source.user_id,source.chat_id,getattr(source,'thread_id',None))
        runner._session_key_for_source=session_key
        runner._peek_session_state=lambda key:runner.state if key==session_key(active.source) else None
        runner.state=SimpleNamespace(turn=SimpleNamespace(event=active))
        return runner,active

    def register_default(self, event):
        from gateway import session_context
        source=event.source
        tokens=session_context.set_session_vars(platform=source.platform.value,profile=source.profile,
            user_id=source.user_id,chat_id=source.chat_id,message_id=event.message_id)
        try:self.assertIsNone(self.default_plugin.pre_llm_call(user_message=event.text))
        finally:session_context.clear_session_vars(tokens)
        return self.default_bridge.event(self.default_plugin._native_identity(event))

    def test_default_busy_stop_cancels_only_real_registered_active_turn_and_fences_commit(self):
        from adapters.p34_host.assisthub_p34_host import BoundResearchPort
        from assisthub_core.core_protocol import CoreError
        runner,active=self.default_runtime()
        older=self.native_event(profile='default',message_id='older',text='completed earlier turn')
        older_key=self.register_default(older)
        who=self.default_plugin._native_identity(active);active_key=self.default_bridge.event(who)
        args={'repo':'org/project'}
        capsule=self.default_bridge.issue(who,'inspect_github',args)
        port=BoundResearchPort(self.root/'p34.sock',self.default_bridge,self.default_bridge.verify(capsule,'inspect_github',args))
        eid=port.create_research_request('inspect_github',capsule['operation'],args)['execution_id']
        attempt=port.begin_attempt(eid)
        stop=self.native_event(profile='default',message_id='stop-default')
        self.assertEqual(asyncio.run(runner._handle_message(stop)),'native-stop')
        self.assertEqual(self.default_cancel_count,1)
        self.assertTrue(self.default_bridge.cancelled(active_key))
        self.assertFalse(self.default_bridge.cancelled(older_key))
        self.assertLess(self.trace.index('native-auth'),self.trace.index('p34-cancel'))
        self.assertLess(self.trace.index('p34-cancel'),self.trace.index('native-busy'))
        with self.assertRaises(CoreError):
            port.record_research_result(eid,attempt['attempt_id'],attempt['generation'],{'execution_id':eid,'status':'ok'})
        with self.default_core.store._lock:
            self.assertEqual(self.default_core.store.conn.execute('SELECT count(*) FROM research_results').fetchone()[0],0)
        # A repeated stop must not select a new running event after the first one.
        newer=self.native_event(profile='default',message_id='newer',text='new turn')
        newer_key=self.register_default(newer);runner.state.turn.event=newer
        self.assertEqual(asyncio.run(runner._handle_message(stop)),'native-stop')
        self.assertEqual(self.default_cancel_count,1)
        self.assertFalse(self.default_bridge.cancelled(newer_key))
        self.assertEqual(self.cancel_count,0)  # never school broker cancellation

    def test_default_idle_or_missing_running_event_does_not_cancel_history(self):
        runner,active=self.default_runtime(busy=False)
        key=self.default_bridge.event(self.default_plugin._native_identity(active))
        stop=self.native_event(profile='default',message_id='stop-idle')
        self.assertEqual(asyncio.run(runner._handle_message(stop)),'native-stop')
        self.assertFalse(self.default_bridge.cancelled(key))
        # Idle stop replay after activity begins remains harmless.
        runner._is_session_running=lambda key:True
        self.assertEqual(asyncio.run(runner._handle_message(stop)),'native-stop')
        self.assertFalse(self.default_bridge.cancelled(key))
        runner.state.turn.event=None
        self.assertEqual(asyncio.run(runner._handle_message(self.native_event(profile='default',message_id='stop-missing'))),'native-stop')
        self.assertEqual(self.default_cancel_count,0)

    def test_default_auth_slash_and_identity_negatives_do_not_cancel(self):
        runner,active=self.default_runtime()
        key=self.default_bridge.event(self.default_plugin._native_identity(active))
        stop=self.native_event(profile='default')
        runner._is_user_authorized_for_source=lambda source:False
        self.assertIsNone(asyncio.run(runner._handle_message(stop)))
        runner._is_user_authorized_for_source=lambda source:True
        runner._check_slash_access=lambda *args:'denied'
        self.assertEqual(asyncio.run(runner._handle_message(stop)),'denied')
        runner._check_slash_access=lambda *args:None
        for index,changes in enumerate(({'user_id':'other'},{'chat_id':'other'},{'profile':'frugal'},
                {'platform':self.platform.TELEGRAM},{'internal':True},{'allow_gateway_control':False},
                {'message_id':''},{'text':'/stop extra'})):
            with self.subTest(changes=changes):
                event=self.native_event(profile='default',message_id='negative-'+str(index))
                for k,v in changes.items():
                    if hasattr(event.source,k):setattr(event.source,k,v)
                    else:setattr(event,k,v)
                asyncio.run(runner._handle_message(event))
        # Even matching wrong stop/active identities cannot bypass fixed host binding.
        wrong=self.native_event(profile='default',user_id='other',message_id='wrong-active')
        runner.state.turn.event=wrong
        runner._peek_session_state=lambda key:runner.state
        asyncio.run(runner._handle_message(self.native_event(profile='default',user_id='other',message_id='wrong-stop')))
        self.assertEqual(self.default_cancel_count,0)
        self.assertFalse(self.default_bridge.cancelled(key))

    def test_default_concurrent_stop_snapshot_wrong_target_and_no_ambient_fallback(self):
        runner,active=self.default_runtime()
        stop=self.native_event(profile='default',message_id='concurrent')
        async def duplicate():return await asyncio.gather(runner._handle_message(stop),runner._handle_message(stop))
        self.assertEqual(asyncio.run(duplicate()),['native-stop','native-stop'])
        self.assertEqual(self.default_cancel_count,1)
        # Registered active input alone grants no authority to an ordinary idle hook.
        self.default_plugin._stops.clear()
        for admission in (False,1):
            asyncio.run(self.default_plugin.pre_command(surface='gateway',command='stop',native_stop_event=stop,
                native_stop_active_event=active,native_stop_admitted=admission))
        with patch.dict(os.environ,HERMES_SESSION_MESSAGE_ID='p34-active',HERMES_SESSION_USER_ID='owner'):
            asyncio.run(self.default_plugin.pre_command(surface='gateway',command='stop'))
        self.assertEqual(self.default_cancel_count,1)
        # Cross-thread/session active pointers are rejected by the native key check.
        other=self.native_event(profile='default',message_id='other-thread')
        other.source.thread_id='other';runner.state.turn.event=other
        asyncio.run(runner._handle_message(self.native_event(profile='default',message_id='cross-thread-stop')))
        self.assertEqual(self.default_cancel_count,1)

    def test_default_unregistered_or_cross_identity_active_event_cannot_cancel_registered_turn(self):
        runner,active=self.default_runtime()
        key=self.default_bridge.event(self.default_plugin._native_identity(active))
        for index,changes in enumerate(({'message_id':'not-registered'},{'user_id':'other'},
                                       {'chat_id':'other'},{'profile':'school'},{'internal':True})):
            target=self.native_event(profile='default',message_id='target-'+str(index))
            for k,v in changes.items():
                if hasattr(target.source,k):setattr(target.source,k,v)
                else:setattr(target,k,v)
            runner.state.turn.event=target
            asyncio.run(runner._handle_message(self.native_event(profile='default',message_id='target-stop-'+str(index))))
            self.assertFalse(self.default_bridge.cancelled(key))
        with self.default_core.store._lock:
            self.assertEqual(self.default_core.store.conn.execute('SELECT count(*) FROM p34_turns WHERE cancelled=1').fetchone()[0],0)



class WecomStopWiringTests(unittest.TestCase):
    """Execute the installed observer block; no socket/provider support fixtures."""
    def test_wecom_stop_owner_profiles_and_admission_guards(self):
        async def run(**changes):
            source = SimpleNamespace(profile='school', platform=SimpleNamespace(value='wecom'))
            event = SimpleNamespace(text='/stop', allow_gateway_control=True)
            values = dict(is_internal=False)
            values.update(changes)
            source.profile = values.pop('profile', 'school')
            source.platform.value = values.pop('platform', 'wecom')
            event.allow_gateway_control = values.pop('control', True)
            calls = []
            async def invoke(*args, **kwargs): calls.append(kwargs)
            runner = SimpleNamespace(_check_slash_access=lambda *a: values.get('denied'),
                _session_key_for_source=lambda s: 'key', _is_session_running=lambda k: False)
            lifecycle = ModuleType('hermes_cli.lifecycle'); lifecycle.ainvoke_hook = invoke
            identity = ModuleType('gateway.session_identity')
            identity.identity_of = lambda s: SimpleNamespace(runtime_profile=s.profile)
            namespace = dict(asyncio=asyncio, logger=logging.getLogger(__name__))
            exec('async def observe(self, event, source, is_internal):\n' + patcher.BLOCK, namespace)
            with patch.dict(sys.modules, {'hermes_cli.lifecycle': lifecycle, 'gateway.session_identity': identity}):
                await namespace['observe'](runner, event, source, values['is_internal'])
            return calls, event
        for profile in ('school', 'default'):
            calls, event = asyncio.run(run(profile=profile))
            self.assertEqual(len(calls), 1)
            self.assertIs(calls[0]['native_stop_event'], event)
            self.assertTrue(calls[0]['native_stop_admitted'])
            self.assertEqual(calls[0]['platform'], 'wecom')
        for change in ({'is_internal': True}, {'control': False}, {'denied': 'denied'},
                       {'profile': 'wecom-office'}, {'platform': 'telegram'}):
            self.assertEqual(asyncio.run(run(**change))[0], [])

    def test_snapshot_v3_upgrade_idempotence_and_drift_refusal(self):
        snapshot = Path.home() / 'Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017'
        source = (snapshot / 'gateway/run_inbound.py').read_text()
        installed = patcher.patched_source(source)
        self.assertIn('("feishu", "lark", "wecom")', installed)
        self.assertEqual(patcher.patched_source(installed), installed)
        with self.assertRaises(ValueError):
            patcher.patched_source(installed.replace('timeout=2.5', 'timeout=25'))


if __name__ == '__main__':
    unittest.main()
