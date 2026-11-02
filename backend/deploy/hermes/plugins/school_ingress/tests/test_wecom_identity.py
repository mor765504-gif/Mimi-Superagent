"""Offline B6 identity checks against the snapshot's task-local session API."""
import asyncio
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[5]
SNAPSHOT = Path.home() / 'Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017'


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class WecomIdentityTests(unittest.TestCase):
    def setUp(self):
        self.scope = {'ASSISTHUB_WECOM_OWNER_USERID': 'run-user',
                      'SCHOOL_OWNER_ID': 'run-user', 'SCHOOL_CHAT_ID': 'private-chat'}
        gateway = ModuleType('gateway')
        secret = ModuleType('agent.secret_scope')
        secret.get_secret = lambda key: self.scope.get(key)
        secret.current_secret_scope = lambda: self.scope
        secret.is_multiplex_active = lambda: False
        identity = ModuleType('gateway.session_identity')
        identity.identity_of = lambda source: NS(runtime_profile=source.profile)
        modules = patch.dict(sys.modules, {'gateway': gateway, 'agent.secret_scope': secret,
                                         'gateway.session_identity': identity})
        modules.start(); self.addCleanup(modules.stop)
        self.context = load(SNAPSHOT / 'gateway/session_context.py', 'gateway.session_context')
        self.addCleanup(lambda: sys.modules.pop('gateway.session_context', None))
        gateway.session_context = self.context
        self.plugins = {name: load(ROOT / f'deploy/hermes/plugins/{name}_ingress/__init__.py',
                                  f'b6_{name}_ingress') for name in ('default', 'school', 'frugal')}
        for plugin in self.plugins.values():
            self.addCleanup(lambda name=plugin.__name__: sys.modules.pop(name, None))

    def session(self, profile, **changes):
        values = dict(platform='wecom', profile=profile, user_id='run-user',
                      chat_id='private-chat', chat_type='dm', message_id='msg-1')
        values.update(changes)
        self.context.set_session_vars(**values)

    def test_owner_dm_raw_userid_chatid_passes_all_plugins(self):
        for name, plugin in self.plugins.items():
            with self.subTest(plugin=name):
                self.session(name)
                who = plugin.session_identity() if name == 'school' else plugin.identity()
                self.assertEqual(who.get('sender', who.get('sender_id')), 'run-user')
                self.assertEqual(who.get('chat', who.get('chat_id')), 'private-chat')

    def test_other_user_group_missing_type_or_owner_refused(self):
        for name, plugin in self.plugins.items():
            for changes in ({'user_id': 'someone'}, {'chat_type': 'group'}, {'chat_type': ''}):
                with self.subTest(plugin=name, changes=changes):
                    self.session(name, **changes)
                    with self.assertRaises(ValueError):
                        plugin.session_identity() if name == 'school' else plugin.identity()
            self.session(name)
            with patch.dict(self.scope, {'ASSISTHUB_WECOM_OWNER_USERID': ''}):
                with self.assertRaises(ValueError):
                    plugin.session_identity() if name == 'school' else plugin.identity()

    def test_wecom_never_uses_feishu_alias(self):
        self.scope.update(FRUGAL_GATEWAY_USER_ID='alias', FRUGAL_OWNER_ID='ou_old',
                          FRUGAL_CHAT_ID='private-chat')
        self.session('frugal', user_id='alias')
        with self.assertRaises(ValueError): self.plugins['frugal'].identity()

    def event(self, **changes):
        source = NS(profile='school', platform=NS(value='wecom'), user_id='run-user',
                    chat_id='private-chat', chat_type='dm', message_id='msg-1')
        for key, value in changes.items(): setattr(source, key, value)
        return NS(source=source, message_id='msg-1', text='student case list admin {}',
                  internal=False, media_urls=[], media_types=[], allow_gateway_control=True)

    def test_school_native_owner_dm_records_and_group_never_records(self):
        plugin = self.plugins['school']
        self.assertIsNone(plugin.pre_gateway_dispatch(event=self.event()))
        self.assertEqual(len(plugin._events), 1)
        plugin._events.clear()
        for changes in ({'user_id': 'someone'}, {'chat_type': 'group'}, {'chat_id': 'other'}):
            self.assertEqual(plugin.pre_gateway_dispatch(event=self.event(**changes))['action'], 'skip')
            self.assertEqual(plugin._events, {})

    def test_school_owner_binding_mismatch_refused(self):
        self.scope['SCHOOL_OWNER_ID'] = 'someone'
        self.session('school')
        with self.assertRaises(ValueError): self.plugins['school'].session_identity()

    def test_school_student_group_change_refuses_before_signing(self):
        plugin = self.plugins['school']
        self.session('school')
        event = self.event()
        event.text='student case read admin case-1'
        self.assertIsNone(plugin.pre_gateway_dispatch(event=event))
        event.source.chat_type='group'
        with patch.object(plugin, 'signer') as signer:
            result=asyncio.run(plugin.pre_command(surface='gateway',command='student',
                native_student_admitted=True,native_student_event=event))
            self.assertEqual(result.state,'refused');signer.assert_not_called()

    def test_default_hooks_refuse_non_owner_before_bridge(self):
        plugin = self.plugins['default']
        self.session('default',user_id='someone')
        with patch.object(plugin, 'bridge') as bridge, patch.object(plugin, 'tool_names',return_value={'inspect':'inspect_github'}):
            self.assertIn('不可用',plugin.pre_llm_call(user_message='inspect')['context'])
            self.assertEqual(plugin.pre_tool_call(tool_name='inspect',args={})['action'],'block')
            bridge.assert_not_called()

    def test_frugal_hook_passes_wecom_owner_dm_and_rejects_other_user(self):
        plugin = self.plugins['frugal']
        calls=[]
        def travel(operation,args):
            calls.append((operation,args))
            return {'material_ref':'material'} if operation=='register_material' else {}
        with patch.object(plugin,'client',return_value=NS(travel=travel)):
            self.session('frugal')
            self.assertIsNone(plugin.pre_llm_call(user_message='compare'))
            self.assertEqual([operation for operation,args in calls],['register_material','register_turn'])
            self.assertEqual(calls[0][1]['sender_id'],'run-user')
            calls.clear();self.session('frugal',user_id='someone')
            self.assertIn('不可用',plugin.pre_llm_call(user_message='compare')['context'])
            self.assertEqual(calls,[])

    def test_default_stop_accepts_owner_dm_but_refuses_group(self):
        plugin = self.plugins['default']
        calls = []
        port = NS(event=lambda who: calls.append(('event', who)),
                  cancel=lambda who: calls.append(('cancel', who)))
        with patch.object(plugin, 'bridge', return_value=port):
            for chat_type in ('group', 'dm'):
                stop = self.event(profile='default', chat_type=chat_type)
                stop.text = '/stop'; stop.message_id = 'stop-' + chat_type
                active = self.event(profile='default', chat_type=chat_type)
                asyncio.run(plugin.pre_command(surface='gateway', command='stop',
                    native_stop_admitted=True, native_stop_event=stop, native_stop_active_event=active))
                self.assertEqual(len(calls), 2 if chat_type == 'dm' else 0)

    def test_feishu_alias_and_default_identity_remain_unchanged(self):
        self.scope.update(FRUGAL_GATEWAY_USER_ID='alias', FRUGAL_OWNER_ID='ou_old',
                          FRUGAL_CHAT_ID='oc_old')
        self.session('frugal', platform='feishu', user_id='alias', chat_id='oc_old', chat_type='p2p')
        self.assertEqual(self.plugins['frugal'].identity()['sender_id'], 'ou_old')
        self.session('default', platform='feishu', user_id='ou_old', chat_id='oc_old', chat_type='p2p')
        self.assertEqual(self.plugins['default'].identity()['sender_id'], 'ou_old')

    def test_frugal_wecom_card_binds_only_owner_dm_without_feishu_reply_override(self):
        plugin = self.plugins['frugal']
        for changes, allowed in (({}, True), ({'chat_type': 'group'}, False), ({'user_id': 'someone'}, False)):
            with self.subTest(changes=changes):
                event = self.event(profile='frugal', **changes)
                event.text='/card button travel:select:token'; event.source.message_id=None
                event.reply_anchor_override=None
                plugin.pre_gateway_dispatch(event)
                self.assertEqual(event.source.message_id, 'msg-1' if allowed else None)
                self.assertIsNone(event.reply_anchor_override)

    def test_wecom_ambient_session_is_never_identity(self):
        from os import environ
        self.context.set_session_vars()
        self.context.reset_session_vars()
        with patch.dict(environ, {'HERMES_SESSION_PLATFORM':'wecom', 'HERMES_SESSION_PROFILE':'frugal',
                'HERMES_SESSION_USER_ID':'run-user','HERMES_SESSION_CHAT_ID':'private-chat',
                'HERMES_SESSION_MESSAGE_ID':'ambient','HERMES_SESSION_CHAT_TYPE':'dm'}):
            with self.assertRaises(ValueError):self.plugins['frugal'].identity()


if __name__ == '__main__': unittest.main()
