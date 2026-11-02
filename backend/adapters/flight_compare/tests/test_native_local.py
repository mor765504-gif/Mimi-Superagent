"""Real Hermes hooks with in-process Core; deliberately not a socket acceptance."""
from core.tests.travel_fixture import travel_write
import importlib.util
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from assisthub_core.store import Store
from assisthub_core.travel.service import TravelService
from core.tests.test_travel_contracts import NOW, query
try:
    from gateway.session_context import set_session_vars, clear_session_vars
    from hermes_cli.plugins import PluginManager
    from agent.secret_scope import set_secret_scope, reset_secret_scope
    HERMES = True
except ImportError:
    HERMES = False

ROOT = Path(__file__).resolve().parents[3]

@unittest.skipUnless(HERMES, 'requires installed Hermes interpreter and PYTHONPATH')
class NativeLocal(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        p = Path(self.tmp.name)
        self.store = Store(p/'db', p/'blobs')
        self.service = TravelService(self.store, 'ou_owner', 'chat', clock=lambda: NOW, allow_synthetic=True)
        self.client = SimpleNamespace(travel=self.service.call)
        spec = importlib.util.spec_from_file_location('frugal_native_local', ROOT/'deploy/hermes/plugins/frugal_ingress/__init__.py')
        self.plugin = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.plugin)
        self.plugin.client = lambda: self.client
        self.manager = PluginManager()
        self.manager._hooks = {'pre_llm_call':[self.plugin.pre_llm_call], 'pre_tool_call':[self.plugin.pre_tool_call]}
        self.scope = set_secret_scope({'FRUGAL_OWNER_ID':'ou_owner','FRUGAL_GATEWAY_USER_ID':'tenant','FRUGAL_CHAT_ID':'chat'})
    def tearDown(self):
        reset_secret_scope(self.scope); self.store.close(); self.tmp.cleanup()
    def turn(self, message, args, user='tenant', chat='chat'):
        tokens = set_session_vars(platform='feishu', chat_id=chat, user_id=user, message_id=message, profile='frugal')
        try:
            self.manager.invoke_hook('pre_llm_call', user_message='查一下机票', session_id='same-session', turn_id=message, is_first_turn=message=='m1')
            return self.manager.invoke_hook('pre_tool_call', tool_name='compare_flights', args=args, tool_call_id=message)[0]
        finally: clear_session_vars(tokens)
    def test_followup_same_session_uses_current_message(self):
        first = self.turn('m1', {'query':query(), 'request_key':'model'})
        self.assertEqual(first['action'], 'modify', first)
        second_query = query(); second_query['adults'] = 2
        second = self.turn('m2', {'query':second_query, 'request_key':first['args']['request_key']})
        self.assertEqual(second['action'], 'modify', second)
        self.assertNotEqual(first['args']['request_key'],second['args']['request_key'])
        self.assertTrue(self.client.travel('authorize_tool', {'tool':'compare_flights','arguments':second['args']})['authorized'])
    def test_wrong_user_chat_and_missing_identity_rejected(self):
        for user,chat in [('stranger','chat'),('tenant','other'),('','chat')]:
            self.assertEqual(self.turn('bad', {'query':query()},user,chat)['action'],'block')
    def test_card_command_registered_and_trusted_event_id_bound(self):
        from hermes_cli.plugins import PluginContext, PluginManifest
        from gateway.session import SessionSource
        from gateway.config import Platform
        from core.tests.test_travel_contracts import offer
        from unittest.mock import Mock
        ctx = PluginContext(PluginManifest(name='frugal_ingress'), self.manager)
        self.plugin.register(ctx)
        self.assertIn('card', self.manager._plugin_commands)
        source = SessionSource(platform=Platform.FEISHU, chat_id='chat', user_id='ou_owner', profile='frugal')
        event = SimpleNamespace(source=source, message_id='card-event', text='/card button {}', internal=False)
        self.manager.invoke_hook('pre_gateway_dispatch', event=event)
        self.assertEqual(source.message_id,'card-event')
        snap=travel_write(self.client.travel, 'start_comparison', {'query':query(),'request_key':'seed'}, owner='ou_owner')
        lease=self.client.travel('lease_job',snap)
        receipt=self.client.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        self.client.travel('finish_job',dict(lease,expected_revision=receipt['revision']))
        snap=self.client.travel('read_comparison',snap)
        actions=self.client.travel('create_actions',snap)
        ref=next(iter(actions.values()))[0]['action_ref']
        def execute(name,args):
            self.assertEqual(name,'mcp__flight_compare__verify_flight_offer')
            self.assertTrue(self.client.travel('authorize_tool',{'tool':'verify_flight_offer','arguments':args})['authorized'])
            return 'verified dispatch'
        ctx.dispatch_tool=Mock(side_effect=execute)
        import json
        handler=self.manager._plugin_commands['card']['handler']
        tokens=set_session_vars(platform='feishu',chat_id='chat',user_id='ou_owner',message_id=source.message_id,profile='frugal')
        try:
            self.assertEqual(handler('button '+json.dumps({'frugal_action_ref':ref})),'verified dispatch')
            self.assertEqual(ctx.dispatch_tool.call_count,1)
            self.assertIn('失败',handler('button '+json.dumps({'frugal_action_ref':'invented'})))
            self.assertEqual(ctx.dispatch_tool.call_count,1)
        finally:clear_session_vars(tokens)
        for user,chat in [('stranger','chat'),('ou_owner','wrong-chat')]:
            tokens=set_session_vars(platform='feishu',chat_id=chat,user_id=user,message_id='negative',profile='frugal')
            try:self.assertIn('失败',handler('button '+json.dumps({'frugal_action_ref':ref})))
            finally:clear_session_vars(tokens)
        self.assertEqual(ctx.dispatch_tool.call_count,1)
        tokens=set_session_vars(platform='feishu',chat_id='chat',user_id='ou_owner',message_id='expired',profile='frugal')
        from datetime import timedelta
        try:
            self.service.clock=lambda:NOW+timedelta(minutes=11)
            self.assertIn('失败',handler('button '+json.dumps({'frugal_action_ref':ref})))
            self.service.clock=lambda:NOW
            self.store.conn.execute('UPDATE travel_comparisons SET revision=revision+1')
            self.assertIn('失败',handler('button '+json.dumps({'frugal_action_ref':ref})))
        finally:clear_session_vars(tokens)
        self.assertEqual(ctx.dispatch_tool.call_count,1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM travel_watches').fetchone()[0],0)
    def test_sample_profile_enables_native_plugin_and_card_command(self):
        import yaml
        from hermes_constants import set_hermes_home_override, reset_hermes_home_override
        from hermes_cli.plugins import get_plugin_manager
        home=Path(self.tmp.name)/'profile'; (home/'plugins').mkdir(parents=True)
        cfg=yaml.safe_load((ROOT/'deploy/hermes/frugal/config.sample.yaml').read_text())
        (home/'config.yaml').write_text(yaml.safe_dump(cfg))
        (home/'plugins/frugal_ingress').symlink_to(ROOT/'deploy/hermes/plugins/frugal_ingress')
        token=set_hermes_home_override(home)
        try:
            manager=get_plugin_manager();manager.discover_and_load()
            self.assertTrue(manager._plugins['frugal_ingress'].enabled)
            self.assertIn('card',manager._plugin_commands)
            self.assertEqual(cfg['onboarding']['profile_build'],'off')
        finally:reset_hermes_home_override(token)

    def test_native_gateway_routes_card_before_unknown_command(self):
        import asyncio
        from unittest.mock import patch
        from hermes_cli.plugins import PluginContext, PluginManifest
        from gateway.run_inbound import GatewayInboundMixin
        from gateway.run import GatewayRunner
        from gateway.session import SessionSource
        from gateway.config import Platform, GatewayConfig
        from gateway.platforms.event import MessageEvent
        ctx=PluginContext(PluginManifest(name='frugal_ingress'),self.manager)
        self.plugin.register(ctx)
        source=SessionSource(platform=Platform.FEISHU,chat_id='chat',user_id='ou_owner',profile='frugal',message_id='invalid-card')
        event=MessageEvent(text='/card button {"frugal_action_ref":"invented"}',source=source)
        runner=SimpleNamespace(_draining=False,config=GatewayConfig(),adapters={},_hm_quick_commands=lambda:{},_session_key_for_source=lambda source:'session')
        runner._set_session_env=GatewayRunner._set_session_env.__get__(runner)
        runner._clear_session_env=GatewayRunner._clear_session_env.__get__(runner)
        runner._session_env_scope=GatewayRunner._session_env_scope.__get__(runner)
        runner._run_in_executor_with_context=asyncio.to_thread
        with patch('hermes_cli.plugins.get_plugin_command_handler',side_effect=lambda name:self.manager._plugin_commands.get(name,{}).get('handler')):
            handled,result,command=asyncio.run(GatewayInboundMixin._hm_dispatch_quick_and_plugin_commands(runner,event,source,'card'))
        self.assertTrue(handled)
        self.assertEqual(command,'card')
        self.assertIn('校验',result)
        self.assertNotIn('Unknown command',result)
    def test_fixture_compare_persists_and_fake_delivery_is_idempotent(self):
        import asyncio
        from adapters.flight_compare.mcp_server import FlightTools
        from adapters.flight_compare.orchestrator import WorkerDeps, run_comparison
        from adapters.flight_compare.tests.test_orchestration import Fake, unavailable_promotions
        from adapters.flight_compare.tests.test_card_delivery import Lark
        from adapters.flight_compare.delivery import deliver
        q=query();q['provider_scope']=['synthetic_ota_a']
        gate=self.turn('fixture-query',{'query':q,'request_key':'untrusted'})
        self.assertEqual(gate['action'],'modify')
        tools=FlightTools(self.client,providers={},run_workers=False)
        first=tools.call('compare_flights',gate['args'])
        cid=first['data']['comparison_id']
        snapshot=asyncio.run(run_comparison({'comparison_id':cid},WorkerDeps(self.client,{'synthetic_ota_a':Fake('synthetic_ota_a','success')},promotion_fetcher=unavailable_promotions)))
        self.assertEqual(len(snapshot['offers']),1)
        self.assertEqual(snapshot['coverage']['sources'][0]['status'],'success')
        duplicate=self.turn('fixture-query',{'query':q,'request_key':'untrusted-again'})
        self.assertEqual(tools.call('compare_flights',duplicate['args'])['data']['comparison_id'],cid)
        fake=Lark();receipt=deliver(self.client,fake,snapshot)
        self.assertEqual(receipt['status'],'sent')
        deliver(self.client,fake,snapshot)
        self.assertEqual(len(fake.calls),1)
        for table,count in [('travel_comparisons',1),('travel_offers',1),('travel_watches',0)]:
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0],count)

    def test_mcp_subprocess_lists_five_tools_without_socket_or_sends(self):
        import json,os,subprocess,sys
        env={'PATH':os.environ['PATH'],'PYTHONPATH':str(ROOT/'core')+':'+str(ROOT),'PYTHONDONTWRITEBYTECODE':'1','ASSISTHUB_CORE_SOCKET':'/nonexistent-p1-no-connect','FRUGAL_LARK_DELIVERY_ENABLED':'false'}
        requests=[{'jsonrpc':'2.0','id':1,'method':'initialize'},{'jsonrpc':'2.0','id':2,'method':'tools/list'}]
        proc=subprocess.run([sys.executable,'-m','adapters.flight_compare.mcp_server'],cwd=ROOT,env=env,input=''.join(json.dumps(r)+'\n' for r in requests),text=True,capture_output=True,timeout=15,check=True)
        replies=[json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(replies),2)
        self.assertEqual({t['name'] for t in replies[1]['result']['tools']},set(self.plugin.TOOLS))

    def test_missing_scoped_binding_cannot_borrow_process_environment(self):
        import os
        from unittest.mock import patch
        scope=set_secret_scope({})
        try:
            with patch.dict(os.environ,{'FRUGAL_GATEWAY_USER_ID':'tenant','FRUGAL_OWNER_ID':'ou_owner','FRUGAL_CHAT_ID':'chat'}):
                self.assertEqual(self.turn('unbound',{'query':query()})['action'],'block')
        finally:reset_secret_scope(scope)

    def test_promotions_card_dispatches_read_tool_and_watch_prompt_never_creates_watch(self):
        import json
        from core.tests.test_travel_contracts import offer
        snap=travel_write(self.client.travel, 'start_comparison', {'query':query(),'request_key':'card-read'}, owner='ou_owner')
        lease=self.client.travel('lease_job',snap)
        receipt=self.client.travel('record_provider_result',dict(lease,provider_id='synthetic_ota_a',status='success',offers=[offer()]))
        self.client.travel('finish_job',dict(lease,expected_revision=receipt['revision']))
        snap=self.client.travel('read_comparison',snap)
        buttons=next(iter(self.client.travel('create_actions',snap).values()))
        called=[]
        def dispatch(name,args):
            called.append(name)
            return self.client.travel('read_comparison',args)['comparison_id']
        ctx=SimpleNamespace(dispatch_tool=dispatch)
        tokens=set_session_vars(platform='feishu',chat_id='chat',user_id='ou_owner',message_id='read-card',profile='frugal')
        try:
            ref=next(b['action_ref'] for b in buttons if b['action']=='promotions')
            self.assertEqual(self.plugin.card_command('button '+json.dumps({'frugal_action_ref':ref}),ctx),snap['comparison_id'])
            self.assertEqual(called,['mcp__flight_compare__get_flight_comparison'])
            ref=next(b['action_ref'] for b in buttons if b['action']=='watch_prompt')
            # A turn is immutable per message id: the same click id cannot be rebound to another action.
            self.assertIn('失败',self.plugin.card_command('button '+json.dumps({'frugal_action_ref':ref}),ctx))
        finally:clear_session_vars(tokens)
        # Hermes gives every card click its own event token, so the next click is a new turn.
        tokens=set_session_vars(platform='feishu',chat_id='chat',user_id='ou_owner',message_id='watch-card',profile='frugal')
        try:
            self.assertIn('尚未创建盯价',self.plugin.card_command('button '+json.dumps({'frugal_action_ref':ref}),ctx))
            self.assertEqual(len(called),1)
        finally:clear_session_vars(tokens)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM travel_watches').fetchone()[0],0)

    def test_synthetic_card_reply_uses_chat_in_native_inline_and_normal_send_paths(self):
        import asyncio
        import json
        from unittest.mock import AsyncMock, Mock, patch
        from hermes_cli.plugins import PluginContext, PluginManifest
        from gateway.run_inbound import GatewayInboundMixin
        from gateway.run import GatewayRunner
        from gateway.session import SessionSource
        from gateway.config import Platform, GatewayConfig
        from gateway.platforms.event import MessageEvent
        from gateway.platforms.base import BasePlatformAdapter, _reply_anchor_for_event
        from plugins.platforms.feishu.adapter import FeishuAdapter
        from core.tests.test_travel_contracts import offer

        ctx = PluginContext(PluginManifest(name='frugal_ingress'), self.manager)
        self.plugin.register(ctx)
        snap = travel_write(self.client.travel, 'start_comparison', {'query':query(), 'request_key':'reply-test'}, owner='ou_owner')
        lease = self.client.travel('lease_job', snap)
        receipt = self.client.travel('record_provider_result', dict(lease, provider_id='synthetic_ota_a', status='success', offers=[offer()]))
        self.client.travel('finish_job', dict(lease, expected_revision=receipt['revision']))
        snap = self.client.travel('read_comparison', snap)
        buttons = next(iter(self.client.travel('create_actions', snap).values()))
        ref = next(b['action_ref'] for b in buttons if b['action']=='watch_prompt')
        runner = SimpleNamespace(_draining=False, config=GatewayConfig(), adapters={}, _hm_quick_commands=lambda:{}, _session_key_for_source=lambda source:'session')
        for name in ('_set_session_env', '_clear_session_env', '_session_env_scope'):
            setattr(runner, name, getattr(GatewayRunner, name).__get__(runner))
        runner._run_in_executor_with_context = asyncio.to_thread

        # Real Feishu raw send branching/builders, with only the SDK execution replaced.
        raw = object.__new__(FeishuAdapter)
        create, reply = Mock(name='create'), Mock(name='reply')
        raw._client = SimpleNamespace(im=SimpleNamespace(v1=SimpleNamespace(message=SimpleNamespace(create=create, reply=reply))))
        raw._run_blocking = AsyncMock(return_value=SimpleNamespace(success=True, message_id='om_fake'))
        calls = []
        async def send(**kwargs):
            calls.append(kwargs)
            return await raw._send_raw_message(chat_id=kwargs['chat_id'], msg_type='text', payload=json.dumps({'text':kwargs['content']}), reply_to=kwargs['reply_to'], metadata=kwargs['metadata'])
        async def handler(event):
            self.manager.invoke_hook('pre_gateway_dispatch', event=event)
            handled, result, command = await GatewayInboundMixin._hm_dispatch_quick_and_plugin_commands(runner, event, event.source, 'card')
            self.assertTrue(handled); self.assertEqual(command, 'card')
            return result
        fake = SimpleNamespace(name='fake-feishu', send=send, _message_handler=handler)
        for name in ('_send_with_retry', '_unwrap_ephemeral', 'send_final_ledgered'):
            setattr(fake, name, getattr(BasePlatformAdapter, name).__get__(fake))
        fake._final_delivery_adapter = lambda source: fake
        fake._record_delivery_obligation = AsyncMock(return_value=None)
        with patch('hermes_cli.plugins.get_plugin_command_handler', side_effect=lambda name:self.manager._plugin_commands.get(name,{}).get('handler')):
            for action_ref in (ref, 'invented'):
                source = SessionSource(platform=Platform.FEISHU, chat_id='chat', user_id='ou_owner', profile='frugal')
                event = MessageEvent(source=source, message_id='c-'+action_ref, text='/card button '+json.dumps({'frugal_action_ref':action_ref}))
                self.assertIsNone(source.message_id)
                # Leaving source empty cannot fix the event-based reply anchor.
                self.assertEqual(_reply_anchor_for_event(event), event.message_id)
                asyncio.run(BasePlatformAdapter._dispatch_inline_reply(fake, event))
                self.assertEqual(source.message_id, event.message_id)
                turn = self.client.travel('read_turn', {'sender_id':'ou_owner','chat_id':'chat','message_id':event.message_id})
                self.assertEqual(turn['message_id'], event.message_id)
                self.assertEqual(bool(turn.get('blocked')), action_ref=='invented')
                self.assertEqual(_reply_anchor_for_event(event), '')
                asyncio.run(BasePlatformAdapter._send_final_text(fake, event, 'session', calls[-1]['content'], {}, False, 0, lambda result:None))
        self.assertEqual(len(calls), 4)
        self.assertIn('尚未创建盯价', calls[0]['content'])
        self.assertIn('失败', calls[2]['content'])
        for call in calls:
            self.assertEqual(call['chat_id'], 'chat')
            self.assertEqual(call['reply_to'], '')
            self.assertFalse(str(call['reply_to']).startswith('c-'))
        for call in raw._run_blocking.call_args_list:
            self.assertIs(call.args[0], create)
            self.assertEqual(call.args[1].request_body.receive_id, 'chat')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM travel_watches').fetchone()[0], 0)

    def test_card_reply_override_is_scoped_and_preserves_normal_message_replies(self):
        from gateway.session import SessionSource
        from gateway.config import Platform
        from gateway.platforms.event import MessageEvent
        for profile,text,mid,internal in [('frugal','hello','om_text',False), ('default','/card button {}','c-other',False), ('frugal','/card button {}','c-internal',True), ('frugal','/card button {}','om_real',False)]:
            source = SessionSource(platform=Platform.FEISHU, chat_id='chat', user_id='ou_owner', profile=profile)
            event = MessageEvent(source=source, message_id=mid, text=text, internal=internal)
            self.plugin.pre_gateway_dispatch(event=event)
            self.assertIsNone(event.reply_anchor_override)
