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

class HTTPStatusFetchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir='/tmp/assisthub-qle-20261007/L/status')
        self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.candidate=resolution().candidates[0]

    def test_http_failure_exposes_only_safe_integer_and_cleans_without_body_read(self):
        for status in (401,403,404,410,429,400,500,503,599,204):
            response=Response(b'body credential=synthetic-secret',status=status,
                              headers={'set-cookie':'synthetic-secret','location':'locator:secret'})
            response.read=lambda size: self.fail('HTTP failure body must not be read')
            transport=Transport([response])
            fetcher=SecureFetcher(self.root,resolver=lambda h,p:['93.184.216.34'],
                                  transport=transport,clock=self.clock)
            with self.subTest(status=status),self.assertRaises(FetchError) as caught:
                fetcher.fetch(self.candidate,'https://example.org/a?token=synthetic-secret')
            error=caught.exception
            self.assertEqual(error.http_status,status)
            self.assertIs(type(error.http_status),int)
            self.assertEqual(str(error),'http_failed'); self.assertEqual(error.args,('http_failed',))
            self.assertEqual(vars(error),{'http_status':status})
            self.assertNotIn('synthetic-secret',repr(error))
            self.assertTrue(response.closed); self.assertFalse(list(self.root.iterdir()))
            self.assertEqual(len(transport.calls),1)

    def test_fetcherror_preserves_legacy_args_string_and_valueerror_type(self):
        for args in ((),('download_failed',),('legacy',17)):
            error=FetchError(*args)
            self.assertIsInstance(error,ValueError)
            self.assertEqual(error.args,args); self.assertEqual(str(error),str(ValueError(*args)))
            self.assertIsNone(error.http_status)
        error=FetchError('http_failed',http_status=403)
        self.assertEqual(error.http_status,403); self.assertEqual(str(error),'http_failed')

    def test_fetcherror_never_coerces_untrusted_status_values(self):
        for status in (None,True,False,'403',403.0,float('nan'),{},[],99,600,-1):
            with self.subTest(status=type(status).__name__):
                self.assertIsNone(FetchError('http_failed',http_status=status).http_status)
        for status in (100,200,403,599):
            self.assertEqual(FetchError('http_failed',http_status=status).http_status,status)

    def test_malformed_response_status_stays_unclassified_and_cleanup_is_safe(self):
        for status in ('403',True,403.0,600):
            response=Response(status=status)
            fetcher=SecureFetcher(self.root,resolver=lambda h,p:['93.184.216.34'],
                                  transport=Transport([response]),clock=self.clock)
            with self.subTest(status=status),self.assertRaises(FetchError) as caught:
                fetcher.fetch(self.candidate,'https://example.org/a')
            self.assertIsNone(caught.exception.http_status)
            self.assertEqual(str(caught.exception),'http_failed')
            self.assertTrue(response.closed); self.assertFalse(list(self.root.iterdir()))
    def test_policy_failure_has_no_http_status_and_does_not_request_denied_target(self):
        fetcher=SecureFetcher(self.root,resolver=lambda h,p:['10.0.0.1'],
                              transport=Transport([Response(status=403)]),clock=self.clock)
        with self.assertRaises(FetchError) as caught:
            fetcher.fetch(self.candidate,'https://example.org/a')
        self.assertEqual(str(caught.exception),'unsafe_address')
        self.assertIsNone(caught.exception.http_status)
        self.assertFalse(fetcher.transport.calls); self.assertFalse(list(self.root.iterdir()))
