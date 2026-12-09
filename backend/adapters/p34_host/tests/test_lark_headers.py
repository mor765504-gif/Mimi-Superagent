"""Real HTTPResponse parsing with synthetic wire data; no network or tokens."""
import http.client
import io
import unittest
from unittest.mock import Mock, patch

from adapters.p34_host.documents import LarkHTTP


class MemorySocket:
    def __init__(self, data): self.data = data
    def makefile(self, mode): return io.BytesIO(self.data)


class LarkHeaderTests(unittest.TestCase):
    def request(self, headers, body=b'{"code":0}', status=200, peer='8.8.8.8'):
        wire = ('HTTP/1.1 '+str(status)+' Test\r\n'+headers+'\r\n\r\n').encode()+body
        response = http.client.HTTPResponse(MemorySocket(wire)); response.begin()
        raw, secure, connection, context = Mock(), Mock(), Mock(), Mock()
        raw.getpeername.return_value = (peer, 443)
        context.wrap_socket.return_value = secure
        connection.getresponse.return_value = response
        self.connection, self.raw, self.context = connection, raw, context
        try:
            with patch('adapters.p34_host.documents._target', return_value=('8.8.8.8',)), \
                 patch('adapters.p34_host.documents.socket.socket', return_value=raw), \
                 patch('adapters.p34_host.documents.ssl.create_default_context', return_value=context), \
                 patch('adapters.p34_host.documents.http.client.HTTPConnection', return_value=connection), \
                 patch('adapters.p34_host.documents.threading.Timer'):
                return LarkHTTP().request('POST', '/auth/v3/tenant_access_token/internal', json_body={})
        finally:
            response.close()

    def test_observed_duplicate_server_timing_accepts_auth_json(self):
        result = self.request('Content-Length: 10\r\nContent-Type: application/json\r\n'
                              'Server-Timing: fixture-a\r\nserver-timing: fixture-b')
        self.assertEqual(result, {'code': 0})
        self.raw.connect.assert_called_once_with(('8.8.8.8', 443))
        self.context.wrap_socket.assert_called_once_with(self.raw, server_hostname='open.larksuite.com')
        self.assertEqual(self.connection.request.call_args.args[:2],
                         ('POST', '/open-apis/auth/v3/tenant_access_token/internal'))
        self.assertEqual(self.connection.request.call_args.kwargs['headers']['Accept-Encoding'], 'identity')

    def test_unrelated_standard_repeated_headers_are_ignored(self):
        self.assertEqual(self.request('Content-Length: 10\r\nVary: Origin\r\nVary: Accept'), {'code': 0})

    def test_security_header_duplicates_still_rejected_case_insensitively(self):
        for name, value in (('Content-Length', '10'), ('Transfer-Encoding', 'chunked'),
                            ('Content-Encoding', 'identity'), ('Content-Type', 'application/json'),
                            ('Content-Range', 'bytes 0-9/10'), ('Location', '/other'),
                            ('Connection', 'close'), ('Trailer', 'Digest')):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'lark_duplicate_headers'):
                self.request(name+': '+value+'\r\n'+name.lower()+': '+value)

    def test_conflicting_length_and_transfer_framing_rejected(self):
        with self.assertRaisesRegex(ValueError, 'lark_duplicate_headers'):
            self.request('Content-Length: 10\r\ncontent-length: 11')
        with self.assertRaisesRegex(ValueError, 'lark_ambiguous_framing'):
            self.request('Content-Length: 10\r\nTransfer-Encoding: chunked')

    def test_encoding_redirect_and_size_limits_unchanged(self):
        for headers, status, reason in (
                ('Content-Length: 10\r\nContent-Encoding: gzip', 200, 'lark_http_unavailable'),
                ('Content-Length: 10\r\nLocation: https://example.invalid/', 302, 'lark_http_unavailable'),
                ('Content-Length: 1000001', 200, 'lark_response_limit'),
                ('Content-Length: 11', 200, 'lark_response_limit_or_truncation'),
                ('Content-Type: application/json', 200, 'lark_unframed_response')):
            with self.subTest(headers=headers), self.assertRaisesRegex(ValueError, reason):
                self.request(headers, status=status)
            self.assertEqual(self.connection.request.call_count, 1)

    def test_peer_mismatch_still_fails_before_request(self):
        with self.assertRaisesRegex(ValueError, 'lark_peer_mismatch'):
            self.request('Content-Length: 10', peer='1.1.1.1')
        self.connection.request.assert_not_called()
