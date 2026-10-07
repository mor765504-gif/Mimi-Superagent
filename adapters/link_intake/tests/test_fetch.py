import io
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone
from adapters.link_intake.fetch import SecureFetcher, FetchError, PinnedHTTPTransport
from adapters.link_intake.tests.test_contracts import resolution

PDF = b'%PDF-1.4\nsynthetic\n%%EOF\n'
class Response:
    def __init__(self, content=PDF, status=200, headers=None):
        self.status = status; self.headers = headers or {}; self.body = io.BytesIO(content)
        self.closed = False
    def read(self, size): return self.body.read(size)
    def close(self): self.closed = True

class Transport:
    def __init__(self, responses): self.responses=list(responses); self.calls=[]
    def open(self, url, addresses):
        self.calls.append((url,addresses)); return self.responses.pop(0)

class FetchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp/assisthub-qle-20261007/L')
        self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.candidate=resolution().candidates[0]
    def fetcher(self, responses, dns=None, **kw):
        self.transport=Transport(responses)
        return SecureFetcher(self.root, resolver=dns or (lambda h,p:['93.184.216.34']),
                             transport=self.transport, clock=self.clock, **kw)
    def test_interrupted_download_leaves_no_complete_stage(self):
        response=Response()
        response.read=lambda size: (_ for _ in ()).throw(OSError('raw private URL must not leak'))
        with self.assertRaisesRegex(FetchError,'download_failed'):
            self.fetcher([response]).fetch(self.candidate,'https://example.org/a')
        self.assertEqual(list(self.root.iterdir()),[]); self.assertTrue(response.closed)
    def test_length_mismatch_and_size_limit_clean_partial(self):
        for response,opts in ((Response(headers={'content-length':'100'}),{}),
                              (Response(),{'max_bytes':5}), (Response(headers={'content-encoding':'gzip'}),{})):
            with self.assertRaises(FetchError):
                self.fetcher([response],**opts).fetch(self.candidate,'https://example.org/a')
            self.assertEqual(list(self.root.iterdir()),[])
    def test_redirect_every_hop_and_dns_rebinding_pinned(self):
        response=Response(status=302,headers={'location':'https://safe.org/start'})
        next_response=Response(status=307,headers={'location':'http://169.254.169.254/latest'})
        with self.assertRaisesRegex(FetchError,'unsafe_address'):
            self.fetcher([response,next_response],dns=lambda h,p:[h] if h[0].isdigit() else ['93.184.216.34']).fetch(self.candidate,'https://example.org/a')
        self.assertEqual(len(self.transport.calls),2)
        self.assertTrue(response.closed and next_response.closed)
        self.assertEqual(list(self.root.iterdir()),[])
    def test_initial_mixed_dns_loopback_ipv6_mapped_and_credential_urls(self):
        for addresses in (['127.0.0.1'],['93.184.216.34','10.0.0.1'],['::1'],['::ffff:127.0.0.1'],[],['100.64.0.1']):
            f=self.fetcher([],dns=lambda h,p:addresses)
            with self.subTest(addresses=addresses),self.assertRaises(FetchError):
                f.fetch(self.candidate,'https://example.org/a')
            self.assertFalse(self.transport.calls)
        with self.assertRaises(FetchError):
            self.fetcher([]).fetch(self.candidate,'https://u:p@example.org/a')
    def test_expired_candidate_and_redirect_loop_blocked(self):
        from dataclasses import replace
        with self.assertRaisesRegex(FetchError,'expired'):
            self.fetcher([]).fetch(replace(self.candidate,expires_at='2026-10-06T01:00:00+00:00'),'https://example.org/a')
        with self.assertRaisesRegex(FetchError,'redirect_limit'):
            self.fetcher([Response(status=302,headers={'location':'/a'})]*3,max_redirects=2).fetch(self.candidate,'https://example.org/a')
    def test_streams_real_bytes_and_never_calls_unbounded_read(self):
        response=Response(PDF+b'x'*(9*1024*1024)); original=response.read
        def read(size):
            self.assertGreater(size,0); self.assertLessEqual(size,65536); return original(size)
        response.read=read
        stage=self.fetcher([response]).fetch(self.candidate,'https://example.org/a')
        self.assertGreater(stage.bytes,8*1024*1024)
        self.assertEqual((self.root/stage.name).read_bytes(),PDF+b'x'*(9*1024*1024))
    def test_default_transport_dials_only_verified_ip_retains_tls_hostname(self):
        from unittest.mock import patch, MagicMock
        transport=PinnedHTTPTransport()
        sock=MagicMock(); wrapped=MagicMock(); context=MagicMock(); context.wrap_socket.return_value=wrapped
        with patch('adapters.link_intake.fetch.socket.create_connection',return_value=sock) as dial, \
             patch('adapters.link_intake.fetch.ssl.create_default_context',return_value=context), \
             patch('http.client.HTTPConnection.getresponse') as response:
            response.return_value.status=200; response.return_value.getheaders.return_value=[]
            transport.open('https://example.org/a',('93.184.216.34',))
        self.assertEqual(dial.call_args.args[0],('93.184.216.34',443))
        self.assertEqual(context.wrap_socket.call_args.kwargs['server_hostname'],'example.org')
