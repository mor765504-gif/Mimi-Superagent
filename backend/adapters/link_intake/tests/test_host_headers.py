"""Privileged transport hooks retain framing, pinning and header multiplicity."""
import io
import unittest
from unittest.mock import MagicMock,patch
from adapters.link_intake.fetch import PinnedHTTPTransport,FetchError
from adapters.link_intake.tests.test_fetch import _PinnedSocket

class HostHeadersTests(unittest.TestCase):
    def request(self,transport,url='https://www.douyin.com/video/12345678',post=False):
        sock=_PinnedSocket(content=b'body')
        sock.raw=b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\nSet-Cookie: a=one; Secure\r\nSet-Cookie: b=two; Secure\r\n\r\nbody'
        context=MagicMock();context.wrap_socket.return_value=sock
        with patch('adapters.link_intake.fetch.socket.create_connection',return_value=sock) as dial,\
             patch('adapters.link_intake.fetch.ssl.create_default_context',return_value=context):
            response=(transport.open_post(url,('93.184.216.34',),body=b'f.req=test',content_type='application/x-www-form-urlencoded')
                      if post else transport.open(url,('93.184.216.34',)))
        self.assertEqual(dial.call_args.args[0],('93.184.216.34',443))
        self.assertEqual(context.wrap_socket.call_args.kwargs['server_hostname'],url.split('/')[2])
        return b''.join(sock.sent).decode('ascii'),response

    def test_default_two_argument_open_and_native_cookie_header_list(self):
        wire,response=self.request(PinnedHTTPTransport())
        self.assertNotIn('Cookie:',wire)
        self.assertEqual(getattr(response,'header_fields',None),
            (('Content-Length','4'),('Set-Cookie','a=one; Secure'),('Set-Cookie','b=two; Secure')))
        response.close()

    def test_invocation_hook_is_same_origin_only_and_fixed_headers_are_retained(self):
        class Guest(PinnedHTTPTransport):
            def request_headers(self,url):
                return {'User-Agent':'fixture-UA','Cookie':'ttwid=fixture-only','uifid':'fixture-ui'} if url.startswith('https://www.douyin.com/') else {}
        wire,response=self.request(Guest(),post=True)
        self.assertIn('Cookie: ttwid=fixture-only',wire)
        self.assertIn('User-Agent: fixture-UA',wire)
        self.assertIn('Accept-Encoding: identity',wire)
        self.assertIn('Connection: close',wire)
        self.assertIn('Content-Type: application/x-www-form-urlencoded',wire)
        response.close()
        wire,response=self.request(Guest(),url='https://cdn.example.org/video.mp4')
        self.assertNotIn('Cookie:',wire);self.assertNotIn('uifid:',wire);response.close()

    def test_framing_override_case_duplicates_crlf_and_nonstring_values_fail_closed(self):
        forbidden=('Host','Connection','Content-Length','Transfer-Encoding','Accept-Encoding','Content-Type','TE','Trailer','Upgrade','Proxy-Authorization')
        rows=[{name:'override'} for name in forbidden]+[{'User-Agent':'bad\r\nInjected: yes'},
            {'Cookie':12},{'Cookie':'a=1','cookie':'b=2'},{'bad name':'x'}]
        for headers in rows:
            class Bad(PinnedHTTPTransport):
                def request_headers(self,url):return headers
            with self.subTest(names=list(headers)),self.assertRaisesRegex(FetchError,'request_headers_invalid'):
                self.request(Bad())
