import contextvars
import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

class IngressTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('adapters.mimi_desk.ingress')
        self.native_identity = self.module.session_identity
        self.source = {'chat_type': 'dm', 'chat_id': 'synthetic-dm', 'session_id': 'synthetic-session',
                       'user_id': 'synthetic-owner', 'message_id': 'synthetic-event',
                       'profile': 'default', 'platform': 'wecom'}
        self.binding = {'owner': 'synthetic-owner'}
        self.addCleanup(patch.stopall)
        patch.object(self.module, 'session_identity', side_effect=lambda: dict(self.source)).start()
        patch.object(self.module, 'binding', return_value=self.binding).start()

    def test_hook_overwrites_forged_origin(self):
        result = self.module.pre_tool_call('mcp__mimi_desk__ask_frugal', {
            'task': 'compare fares', '_desk_session': {'chat_type': 'group'}, '_school_turn': {'forged': True}})
        self.assertEqual(result['action'], 'modify')
        self.assertEqual(result['args']['_desk_session'], self.source)
        self.assertNotIn('_school_turn', result['args'])
        self.assertIsNone(self.module.pre_tool_call('web_search', {'query': 'public'}))

    def test_hook_blocks_group_nonowner_wrong_profile_and_missing_session(self):
        for source in (dict(self.source, chat_type='group'), dict(self.source, user_id='other'),
                       dict(self.source, profile='wecom-office'), {}):
            self.source = source
            self.assertEqual(self.module.pre_tool_call('mcp__mimi_desk__ask_frugal', {'task': 'x'})['action'], 'block')

    def test_school_is_blocked_even_with_old_credentials(self):
        for name in ('ask_school', 'mcp__mimi_desk__ask_school'):
            result = self.module.pre_tool_call(name, {'task': 'query', '_school_turn': {'old': True}})
            self.assertEqual(result['action'], 'block')

    def test_warning_has_safe_reason_and_type_without_raw_details(self):
        for error, reason in ((ValueError('actual_session_required'), 'actual_session_required'),
                              (RuntimeError('secret=do-not-log'), 'ingress_failure')):
            with patch.object(self.module, 'session_identity', side_effect=error), \
                    self.assertLogs(self.module.logger, level='WARNING') as logs:
                self.assertEqual(self.module.pre_tool_call('ask_frugal', {'task': 'private text'})['action'], 'block')
            self.assertEqual(len(logs.output), 1)
            self.assertIn('exception=' + type(error).__name__, logs.output[0])
            self.assertIn('reason=' + reason, logs.output[0])
            self.assertNotIn('secret=', logs.output[0])
            self.assertNotIn('private text', logs.output[0])

    def test_source_reads_contextvars_never_ambient_environment(self):
        # Mirrors the read-only snapshot's ContextVar API, no Hermes installation
        # required to run this suite on a different machine.
        unset = object()
        keys = {'chat_type': 'CHAT_TYPE', 'chat_id': 'CHAT_ID', 'session_id': 'ID', 'user_id': 'USER_ID',
                'message_id': 'MESSAGE_ID', 'profile': 'PROFILE', 'platform': 'PLATFORM'}
        variables = {'HERMES_SESSION_'+suffix: contextvars.ContextVar(suffix, default=unset)
                     for suffix in keys.values()}
        native = SimpleNamespace(_VAR_MAP=variables, _UNSET=unset, session_context_engaged=lambda: True)
        with patch.dict(sys.modules, {'gateway': SimpleNamespace(session_context=native)}):
            with self.assertRaises(ValueError):
                self.native_identity()
            for key, suffix in keys.items():
                variables['HERMES_SESSION_'+suffix].set(self.source[key])
            self.assertEqual(self.native_identity(), self.source)

    def test_register_declares_supported_hooks(self):
        calls = []
        factories = []
        self.module.register(SimpleNamespace(register_hook=lambda name, callback: calls.append(name),
            register_platform_handler=lambda name, callback: factories.append(name)))
        self.assertEqual(set(calls), {'pre_tool_call'})
        self.assertEqual(factories, ['api_server'])
