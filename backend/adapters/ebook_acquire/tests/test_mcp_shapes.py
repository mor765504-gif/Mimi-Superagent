"""Durable regressions promoted from the original adapter triage evidence."""
import asyncio
import unittest
from adapters.ebook_acquire.mcp_server import EbookMCPServer

class Regressions(unittest.TestCase):

    def test_F03_ebook_shapes(self):
        server = object.__new__(EbookMCPServer)
        server.service = object()
        for msg in ([], None, {'id': 1, 'method': 'tools/call', 'params': [1]}, {'id': 1, 'method': 'tools/call', 'params': {}}):
            self.assertIn('error', asyncio.run(server.handle(msg)))

    def test_invalid_shapes_do_not_call_service_and_valid_reads_survive(self):
        from unittest.mock import Mock
        server = object.__new__(EbookMCPServer)
        server.service = Mock()
        requests = [({'id': 1, 'method': []}, -32600), ({'id': 1, 'method': 'initialize', 'params': []}, -32602)]
        for params in (None, [], {}, {'name': []}, {'name': 'get_ebook_request', 'arguments': []}):
            requests.append(({'id': 1, 'method': 'tools/call', 'params': params}, -32602))
        for message, code in requests:
            response = asyncio.run(server.handle(message))
            self.assertEqual(response['error']['code'], code)
            self.assertEqual(response['id'], 1)
        self.assertIsNone(asyncio.run(server.handle({'method': 'tools/call', 'params': {'name': 'find_ebooks', 'arguments': {'query': {'title': 'Example'}}}})))
        self.assertEqual(server.service.mock_calls, [])
        server.service.get_ebook_request.return_value = {'request_id': 'saved', 'status': 'ok'}
        response = asyncio.run(server.handle({'id': 2, 'method': 'tools/call', 'params': {'name': 'get_ebook_request', 'arguments': {'request_id': 'saved'}}}))
        self.assertFalse(response['result']['isError'])
        server.service.get_ebook_request.assert_called_once_with(request_id='saved')
