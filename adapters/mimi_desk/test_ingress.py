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
        self.binding = {'owner': 'synthetic-owner', 'school_owner': 'synthetic-owner',
                        'school_chat': 'synthetic-dm', 'school_key_file': '/unused-test-key'}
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

    def test_school_uses_existing_signer_and_payload_binding(self):
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        signer = TurnSigner(b's' * 32, owner='synthetic-owner', chat='synthetic-dm')
        event = {'sender': 'synthetic-owner', 'chat': 'synthetic-dm', 'event_id': 'synthetic-event',
                 'profile': 'secretary-school', 'text': 'original native text'}
        with patch.object(self.module, 'current_event', return_value=event), \
                patch.object(self.module, 'school_signer', return_value=signer):
            result = self.module.pre_tool_call('mcp__mimi_desk__ask_school', {'task': 'learned facts', 'context': 'book one'})
        self.assertEqual(result['action'], 'modify')
        query = {'query': 'learned facts\n\nContext:\nbook one'}
        verifier = TurnVerifier(b's' * 32, owner=event['sender'], chat=event['chat'])
        self.assertEqual(verifier.verify(result['args']['_school_turn'], 'query_learned_material', query), event)
        self.binding['school_chat'] = 'other-chat'
        self.assertEqual(self.module.pre_tool_call('ask_school', {'task': 'x'})['action'], 'block')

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
        self.module.register(SimpleNamespace(register_hook=lambda name, callback: calls.append(name)))
        self.assertEqual(set(calls), {'pre_gateway_dispatch', 'pre_tool_call'})
