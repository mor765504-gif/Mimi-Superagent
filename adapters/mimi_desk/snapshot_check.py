"""Explicit offline compatibility check; run with the read-only snapshot on PYTHONPATH."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import yaml
from gateway import session_context
from gateway.config import PlatformConfig
from gateway.session_identity import RoutingIdentity
from tools.mcp_tool_schema import mcp_prefixed_tool_name

from . import ingress


class SnapshotCompatibility(unittest.TestCase):
    def test_real_contextvars_and_registered_names(self):
        tokens = session_context.set_session_vars(platform='wecom', chat_id='synthetic-dm', chat_type='dm',
            user_id='synthetic-owner', session_id='synthetic-session', message_id='synthetic-event', profile='default')
        try:
            self.assertEqual(ingress.session_identity()['chat_type'], 'dm')
            self.assertEqual(mcp_prefixed_tool_name('mimi-desk', 'ask_frugal'), 'mcp__mimi_desk__ask_frugal')
        finally:
            session_context.clear_session_vars(tokens)
        with self.assertRaises(ValueError):
            ingress.session_identity()

    def test_actual_platform_config_promotes_loopback_fields(self):
        root = Path(__file__).resolve().parents[2]
        for path in [*(root / 'deploy/hermes').glob('*/api_server.snippet.yaml'),
                     root / 'deploy/hermes/maint-api_server.snippet.yaml']:
            cfg = PlatformConfig.from_dict(yaml.safe_load(path.read_text())['platforms']['api_server'])
            self.assertTrue(cfg.enabled)
            self.assertIn(cfg.extra.get('host'), (None, '127.0.0.1'))
            self.assertNotIn('port', cfg.extra)
            self.assertNotIn('key', cfg.extra)

    def test_native_event_context_to_existing_school_signature(self):
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        config = {'owner': 'synthetic-owner', 'school_owner': 'synthetic-owner',
                  'school_chat': 'synthetic-dm', 'school_key_file': '/unused-test-key'}
        source = SimpleNamespace(platform=SimpleNamespace(value='wecom'), chat_type='dm',
                                 user_id='synthetic-owner', chat_id='synthetic-dm', message_id='snapshot-event',
                                 _identity=RoutingIdentity('default', 'default', Path('/unused'), Path('/unused')))
        event = SimpleNamespace(source=source, message_id='snapshot-event', text='native original question', internal=False)
        signer = TurnSigner(b's' * 32, owner=config['owner'], chat=config['school_chat'])
        tokens = session_context.set_session_vars(platform='wecom', chat_id=source.chat_id, chat_type='dm',
            user_id=source.user_id, session_id='synthetic-session', message_id=event.message_id, profile='default')
        try:
            with patch.object(ingress, 'binding', return_value=config), patch.object(ingress, 'school_signer', return_value=signer):
                ingress.pre_gateway_dispatch(event)
                receipt = ingress.pre_tool_call(mcp_prefixed_tool_name('mimi-desk', 'ask_school'), {'task': 'query'})
            self.assertEqual(receipt['action'], 'modify')
            signed = receipt['args']['_school_turn']
            verifier = TurnVerifier(b's' * 32, owner=config['owner'], chat=config['school_chat'])
            self.assertEqual(verifier.verify(signed, 'query_learned_material', {'query': 'query'})['text'], event.text)
            source.chat_type = 'group'
            source.message_id = event.message_id = 'group-event'
            with patch.object(ingress, 'binding', return_value=config):
                ingress.pre_gateway_dispatch(event)
            with self.assertRaises(ValueError):
                ingress.current_event({'user_id': source.user_id, 'chat_id': source.chat_id, 'message_id': 'group-event'})
        finally:
            session_context.clear_session_vars(tokens)
