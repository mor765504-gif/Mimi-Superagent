"""Review the native HTTP framing with in-memory streams; no network allowed."""
import http.client
import io
import socket
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from adapters.p34_host.http import PinnedTransport, WireResponse


class MemorySocket:
    def __init__(self, raw):
        self.raw = raw
    def makefile(self, mode):
        return io.BytesIO(self.raw)


class NativeTransportTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS forbidden'))
        p.start(); self.addCleanup(p.stop)

    def wire(self, raw):
        response = http.client.HTTPResponse(MemorySocket(raw))
        response.begin()
        conn = Mock(sock=None)
        timer = Mock()
        return WireResponse(response, conn, '8.8.8.8', timer)

    def test_native_content_length_truncation_is_rejected(self):
        response = self.wire(b'HTTP/1.1 200 OK\r\nContent-Length: 6\r\n\r\nabc')
        self.assertEqual(response.read(8, deadline=time.monotonic()+1), b'abc')
        with self.assertRaises(ValueError):
            response.read(8, deadline=time.monotonic()+1)
        response.close()

    def test_native_chunked_truncation_and_unframed_success_are_rejected(self):
        response = self.wire(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nabc')
        with self.assertRaises(http.client.IncompleteRead):
            response.read(8, deadline=time.monotonic()+1)
        response.close()
        with self.assertRaises(ValueError):
            self.wire(b'HTTP/1.1 200 OK\r\n\r\nabc')

    def test_native_duplicate_and_conflicting_framing_headers_are_rejected(self):
        for headers in (b'Content-Length: 3\r\nContent-Length: 3',
                        b'Content-Length: 3\r\nTransfer-Encoding: chunked'):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                self.wire(b'HTTP/1.1 200 OK\r\n'+headers+b'\r\n\r\nabc')

    def test_tls_connects_numeric_pin_with_original_hostname_and_get(self):
        raw, secure = Mock(), Mock()
        raw.getpeername.return_value = ('8.8.8.8', 443)
        conn = Mock()
        conn.getresponse.return_value = SimpleNamespace(status=200, chunked=False,
            getheaders=lambda: [('Content-Length','3')], close=Mock())
        context = Mock()
        context.wrap_socket.return_value = secure
        with patch('adapters.p34_host.http.socket.socket', return_value=raw), \
                patch('adapters.p34_host.http.ssl.create_default_context', return_value=context), \
                patch('adapters.p34_host.http.http.client.HTTPConnection', return_value=conn), \
                patch('adapters.p34_host.http.threading.Timer') as timer:
            response = PinnedTransport().open('https://public.example/file?q=1',
                pinned_ips=('8.8.8.8',), deadline=time.monotonic()+1)
            raw.connect.assert_called_once_with(('8.8.8.8',443))
            context.wrap_socket.assert_called_once_with(raw,server_hostname='public.example')
            self.assertEqual(('GET','/file?q=1'), conn.request.call_args.args[:2])
            self.assertEqual('identity', conn.request.call_args.kwargs['headers']['Accept-Encoding'])
            self.assertEqual('8.8.8.8', response.peer_ip)
            response.close()
            timer.return_value.cancel.assert_called_once()
