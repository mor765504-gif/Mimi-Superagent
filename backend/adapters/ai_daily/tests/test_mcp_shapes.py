"""Durable regressions promoted from the original adapter triage evidence."""
import io
import unittest
from adapters.ai_daily import mcp_server as ai

class Regressions(unittest.TestCase):

    def test_F03_ai_shapes_and_notifications(self):
        source = ai.Source(lambda: (_ for _ in ()).throw(AssertionError('notification executed')))
        for msg in ([], 3, None, {'id': 1, 'method': 'tools/call', 'params': [1]}, {'id': 1, 'method': 'tools/call', 'params': {'name': 'get_ai_daily', 'arguments': [1]}}):
            self.assertIn('error', ai.handle_message(msg, source))
        self.assertIsNone(ai.handle_message({'method': 'tools/call', 'params': {'name': 'get_ai_daily'}}, source))
        out = io.StringIO()
        ai.serve(source, io.StringIO('[]\n{"id":2,"method":"tools/list"}\n'), out)
        self.assertEqual(len(out.getvalue().splitlines()), 2)

    def test_schema_and_request_shapes(self):
        source = ai.Source(lambda: (_ for _ in ()).throw(AssertionError('unexpected fetch')))
        for name, args in [('get_ai_daily', {'date': []}), ('search_ai_daily', {'query': None}), ('search_ai_daily', {}), ('get_ai_daily', {'extra': True})]:
            response = ai.handle_message({'id': 7, 'method': 'tools/call', 'params': {'name': name, 'arguments': args}}, source)
            self.assertEqual(response['id'], 7)
            self.assertEqual(response['error']['code'], -32602)
        for method in (None, [], 3):
            response = ai.handle_message({'id': 8, 'method': method}, source)
            self.assertEqual(response['error']['code'], -32600)
        self.assertEqual(ai.handle_message({'id': 9, 'method': 'ping'}, source)['result'], {})
        self.assertEqual(ai.handle_message({'id': None, 'method': 'unknown'}, source)['error']['code'], -32601)
