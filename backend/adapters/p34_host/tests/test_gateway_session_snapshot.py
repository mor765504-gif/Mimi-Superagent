"""Offline regression through the real Hermes 0.21.4 adapter/session boundary.

Set HERMES_SOURCE_ROOT to the read-only snapshot. Core and persistence are real;
only the Core socket transport and operator file locations are replaced.
"""
import asyncio
import contextvars
from pathlib import Path
from types import SimpleNamespace
import os
import sys
import unittest
from unittest.mock import patch

from adapters.p34_host.tests import test_g2_identity_boundary as g2_tests

SNAPSHOT = Path(os.environ['HERMES_SOURCE_ROOT']).expanduser() if os.environ.get('HERMES_SOURCE_ROOT') else None


@unittest.skipUnless(SNAPSHOT, 'HERMES_SOURCE_ROOT not provided; needs the real Hermes gateway source')
class GatewaySessionSnapshotTests(unittest.TestCase):
    setUp = g2_tests.G2IdentityBoundaryTests.setUp

    def prepare(self, *, gateway_chat=False):
        self.assertTrue((SNAPSHOT / 'gateway/run.py').is_file(), 'HERMES_SOURCE_ROOT must contain gateway/run.py')
        sys.path.insert(0, str(SNAPSHOT))
        self.addCleanup(sys.path.remove, str(SNAPSHOT))
        from gateway.config import GatewayConfig, Platform, PlatformConfig
        from gateway.run import GatewayRunner
        from plugins.platforms.wecom.adapter import WeComAdapter
        from agent.secret_scope import set_secret_scope, reset_secret_scope
        from gateway import session_context
        self.sc = session_context
        self.sc.reset_session_vars()
        self.addCleanup(self.sc.reset_session_vars)
        token = set_secret_scope({'ASSISTHUB_WECOM_OWNER_USERID': self.wecom['sender_id'], 'WECOM_ALLOW_ALL_USERS': 'true'})
        self.addCleanup(reset_secret_scope, token)
        env = {'ASSISTHUB_WECOM_OWNER_USERID': self.wecom['sender_id'], 'ASSISTHUB_CORE_SOCKET': '/unused'}
        if gateway_chat:
            env['ASSISTHUB_WECOM_CHAT_ID'] = self.wecom['sender_id']
        guard = patch.dict(os.environ, env, clear=True)
        guard.start(); self.addCleanup(guard.stop)
        self.adapter = WeComAdapter(PlatformConfig(extra={'dm_policy': 'open', 'group_policy': 'open'}))
        self.adapter._text_batch_delay_seconds = 0
        self.runner = object.__new__(GatewayRunner)
        self.runner.config = GatewayConfig()
        self.runner._primary_profile_name = 'default'
        self.runner.adapters = {Platform.WECOM: self.adapter}
        key = self.root / 'key'; key.write_bytes(b'x' * 32); key.chmod(0o600)
        cfg = dict(identity=self.identity, key_file=str(key), state_dir=str(self.root / 'state'), document_env='/unused')
        from adapters.p34_host import assisthub_p34_host as host
        for guard in (patch.object(host, 'config', return_value=cfg), patch.object(host, 'CoreClient', return_value=self.core)):
            guard.start(); self.addCleanup(guard.stop)

    def wecom_event(self, *, req_only=False, group=False, sender=None):
        events = []
        async def capture(event):
            events.append(event)
        self.adapter.handle_message = capture
        body = {'chattype': 'group' if group else 'single', 'from': {'userid': sender or self.wecom['sender_id']},
                'msgtype': 'text', 'text': {'content': 'fixture; claimed session_id=forged'}}
        if not req_only:
            body['msgid'] = 'snapshot-msg-id'
        if group:
            body['chatid'] = 'snapshot-group'
        asyncio.run(self.adapter._dispatch_payload({'cmd': 'aibot_msg_callback',
                    'headers': {'req_id': 'snapshot-req-id'}, 'body': body}))
        self.assertEqual(len(events), 1)
        return events[0]

    def bind(self, event):
        from gateway.session_identity import canonical_identity
        from gateway.session import build_session_context, build_session_key
        canonical_identity(event.source, runner=self.runner, adapter=self.adapter)
        key = build_session_key(event.source)
        entry = SimpleNamespace(session_key=key, session_id='real-durable-id', created_at=None, updated_at=None)
        context = build_session_context(event.source, self.runner.config, entry)
        tokens = self.runner._set_session_env(context)
        self.addCleanup(self.runner._clear_session_env, tokens)
        return key

    def assert_p34(self, event):
        from deploy.hermes.plugins import default_ingress as plugin
        self.bind(event)
        llm_result = plugin.pre_llm_call(event.text)
        result = plugin.pre_tool_call('mcp__public_research__research_public', {'query': 'fixture'})
        self.assertIsNone(llm_result)
        self.assertEqual(result['action'], 'modify', result)
        from adapters.p34_host.assisthub_p34_host import configured_bridge
        turn = configured_bridge().verify(result['args']['_host_ingress'], 'research_public', {'query': 'fixture'})
        self.assertEqual(turn.source_chat, event.source.chat_id)

    def test_wecom_owner_only_gateway_registers_and_issues_real_core_capsule(self):
        self.prepare()
        event = self.wecom_event()
        self.assertEqual((event.source.chat_type, event.source.chat_id), ('dm', self.wecom['sender_id']))
        self.assert_p34(event)

    def test_real_req_id_without_msgid_has_same_authenticated_path(self):
        self.prepare()
        event = self.wecom_event(req_only=True)
        self.assertEqual(event.source.message_id, 'snapshot-req-id')
        self.assert_p34(event)
        from adapters.mimi_desk import ingress
        result = ingress.pre_tool_call('mcp__mimi_desk__ask_frugal', {'task': 'fixture'})
        self.assertEqual(result['action'], 'modify', result)
        self.assertEqual(result['args']['_desk_session']['message_id'], 'snapshot-req-id')

    def test_feishu_uses_same_session_binder_and_p34_passes(self):
        # The old Feishu installation did not yet have the new WeCom owner env.
        self.prepare(gateway_chat=True)
        from plugins.platforms.feishu.adapter import FeishuAdapter
        from gateway.config import Platform
        from gateway.platforms.base import MessageEvent
        adapter = object.__new__(FeishuAdapter)
        adapter.platform = Platform.FEISHU
        adapter.gateway_runner = None
        source = adapter.build_source(chat_id=self.lark['chat_id'], user_id=self.lark['sender_id'],
            chat_type=adapter._resolve_source_chat_type(chat_info={'type': 'private'}, event_chat_type='p2p'),
            message_id='snapshot-feishu-id')
        self.adapter = adapter
        self.runner.adapters[Platform.FEISHU] = adapter
        self.assert_p34(MessageEvent(text='fixture', source=source, message_id=source.message_id))
        self.assertEqual(self.sc._VAR_MAP['HERMES_SESSION_ID'].get(), '')
        from adapters.mimi_desk.ingress import session_identity
        with self.assertRaisesRegex(ValueError, 'trusted_session_required'):
            session_identity()  # Desk remains WeCom-only.

    def test_desk_accepts_bound_gateway_key_when_durable_id_is_empty(self):
        self.prepare()
        key = self.bind(self.wecom_event())
        self.assertEqual(self.sc._VAR_MAP['HERMES_SESSION_ID'].get(), '')
        from adapters.mimi_desk import ingress
        source = ingress.session_identity()
        self.assertTrue(source['session_id'])
        self.assertNotEqual(source['session_id'], 'forged')
        self.assertEqual(source, contextvars.copy_context().run(ingress.session_identity))
        self.runner._get_executor = lambda: None
        self.assertEqual(source, asyncio.run(self.runner._run_in_executor_with_context(ingress.session_identity)))
        result = ingress.pre_tool_call('mcp__mimi_desk__ask_frugal', {'task': 'fixture', '_desk_session': {'session_id': 'forged'}})
        self.assertEqual(result['action'], 'modify', result)
        self.assertEqual(result['args']['_desk_session'], source)
        self.sc._VAR_MAP['HERMES_SESSION_KEY'].set(key + ':other')
        self.assertNotEqual(ingress.session_identity()['session_id'], source['session_id'])
        self.sc._VAR_MAP['HERMES_SESSION_ID'].set('real-durable-id')
        self.assertEqual(ingress.session_identity()['session_id'], 'real-durable-id')
        self.sc._VAR_MAP['HERMES_SESSION_ID'].set('')
        self.sc._VAR_MAP['HERMES_SESSION_KEY'].set('')
        with patch.dict(os.environ, {'HERMES_SESSION_ID': 'forged', 'HERMES_SESSION_KEY': key}):
            self.assertEqual(ingress.pre_tool_call('ask_frugal', {'task': 'fixture'})['action'], 'block')
        self.sc._VAR_MAP['HERMES_SESSION_KEY'].set(key)
        self.sc._VAR_MAP['HERMES_SESSION_ID'].set(self.sc._UNSET)
        with self.assertRaisesRegex(ValueError, 'actual_session_required'):
            ingress.session_identity()
        with self.assertRaisesRegex(ValueError, 'actual_session_required'):
            contextvars.Context().run(ingress.session_identity)

    def test_feishu_owner_only_gateway_also_survives_new_wecom_configuration(self):
        self.test_feishu_uses_same_session_binder_and_p34_passes()
        from deploy.hermes.plugins import default_ingress
        os.environ.pop('ASSISTHUB_WECOM_CHAT_ID')
        self.assertIsNone(default_ingress.pre_llm_call('fixture'))

    def test_group_and_nonowner_never_gain_tools(self):
        for group, sender in ((True, None), (False, 'stranger')):
            with self.subTest(group=group, sender=sender):
                self.prepare(gateway_chat=True)
                event = self.wecom_event(group=group, sender=sender)
                self.bind(event)
                from deploy.hermes.plugins import default_ingress
                from adapters.mimi_desk import ingress
                self.assertIn('可信入口不可用', default_ingress.pre_llm_call('fixture')['context'])
                self.assertEqual(default_ingress.pre_tool_call('mcp__public_research__research_public', {})['action'], 'block')
                self.assertEqual(ingress.pre_tool_call('ask_frugal', {'task': 'fixture'})['action'], 'block')
