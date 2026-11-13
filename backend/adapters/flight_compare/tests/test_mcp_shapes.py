"""Durable regressions promoted from the original adapter triage evidence."""
import unittest
from adapters.flight_compare import mcp_server as flight

class Regressions(unittest.TestCase):

    def test_F03_flight_notification(self):

        class Tools:

            def tool_specs(self):
                return [{'name': 'write'}]

            def call(self, *args):
                raise AssertionError('notification executed')
        self.assertIsNone(flight.dispatch({'method': 'tools/call', 'params': {'name': 'write'}}, Tools()))
        for msg in ([], {'id': 1, 'method': 'tools/call', 'params': [1]}, {'id': 1, 'method': 'tools/call', 'params': {'name': 'write', 'arguments': []}}):
            self.assertIn('error', flight.dispatch(msg, Tools()))

    def test_invalid_names_and_params_preserve_request_id(self):
        from unittest.mock import Mock
        tools = Mock()
        tools.tool_specs.return_value = [{'name': 'write'}]
        for params in (None, [], {'name': []}, {'name': {}}, {'name': 'write', 'arguments': None}):
            result = flight.dispatch({'id': 'r', 'method': 'tools/call', 'params': params}, tools)
            self.assertEqual(result['id'], 'r')
            self.assertEqual(result['error']['code'], -32602)
        tools.call.assert_not_called()
        self.assertEqual(flight.dispatch({'id': 1, 'method': []}, tools)['error']['code'], -32600)
        self.assertEqual(flight.dispatch({'id': None, 'method': 'unknown'}, tools)['error']['code'], -32601)
        self.assertEqual(flight.dispatch({'id': 2, 'method': 'ping'}, tools)['result'], {})
