"""Explicit offline compatibility check; run with the read-only snapshot on PYTHONPATH."""
from pathlib import Path
import unittest

import yaml
from gateway import session_context
from gateway.config import PlatformConfig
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

    def test_school_rejected_in_real_native_session(self):
        tokens = session_context.set_session_vars(platform='wecom', chat_id='test-dm', chat_type='dm',
            user_id='test-owner', session_id='test-session', message_id='test-event', profile='default')
        try:
            receipt = ingress.pre_tool_call(mcp_prefixed_tool_name('mimi-desk', 'ask_school'), {'task': 'query'})
            self.assertEqual(receipt['action'], 'block')
        finally:
            session_context.clear_session_vars(tokens)
