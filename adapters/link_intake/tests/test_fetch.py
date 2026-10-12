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

class _PinnedSocket:
    """Serialized HTTP fixture behind the real http.client adapter, no network."""
    def __init__(self, status=200, content=b'ok'):
        self.raw = ('HTTP/1.1 %d Fixture\r\nContent-Length: %d\r\n\r\n' % (status, len(content))).encode()+content
        self.sent = []; self.closed = False
    def makefile(self, mode): return io.BytesIO(self.raw)
    def sendall(self, data): self.sent.append(data)
    def settimeout(self, timeout): pass
    def do_handshake(self): pass
    def close(self): self.closed = True


class PinnedRouteFallbackTests(unittest.TestCase):
    addresses = ('2606:4700:4700::1111', '93.184.216.34')

    def test_empty_ip_batch_cannot_fall_through_to_http_client_dns(self):
        from unittest.mock import patch
        with patch('adapters.link_intake.fetch.socket.create_connection',
                   side_effect=AssertionError('unpinned hostname dial')) as dial:
            with self.assertRaisesRegex(FetchError, 'unsafe_address'):
                PinnedHTTPTransport().open('http://example.org/a', ())
        dial.assert_not_called()

    def test_unreachable_route_or_family_uses_next_validated_ip_and_retains_tls_identity(self):
        import errno
        from unittest.mock import patch, MagicMock
        for code in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EAFNOSUPPORT):
            sock = _PinnedSocket(); context = MagicMock(); context.wrap_socket.return_value = sock
            with self.subTest(errno=code), \
                 patch('adapters.link_intake.fetch.socket.create_connection', side_effect=[OSError(code, 'unreachable'), sock]) as dial, \
                 patch('adapters.link_intake.fetch.ssl.create_default_context', return_value=context):
                response = PinnedHTTPTransport().open('https://example.org/a', self.addresses)
                self.assertEqual(response.read(2), b'ok')
                response.close()
            self.assertEqual([call.args[0] for call in dial.call_args_list],
                             [(ip, 443) for ip in self.addresses])
            self.assertEqual(context.wrap_socket.call_args.kwargs['server_hostname'], 'example.org')
            self.assertIn(b'Host: example.org', b''.join(sock.sent))
            self.assertTrue(sock.closed)

    def test_fallback_reuses_remaining_monotonic_deadline(self):
        import errno
        from unittest.mock import patch
        now = [100.0]; attempts = []; sock = _PinnedSocket()
        def dial(target, timeout):
            attempts.append((target, timeout))
            if len(attempts) == 1:
                now[0] = 103.0
                raise OSError(errno.ENETUNREACH, 'unreachable')
            return sock
        with patch('adapters.link_intake.fetch.time.monotonic', side_effect=lambda: now[0]), \
             patch('adapters.link_intake.fetch.socket.create_connection', side_effect=dial), \
             patch('adapters.link_intake.fetch.threading.Timer') as timer:
            response = PinnedHTTPTransport(timeout=30).open('http://example.org/a', self.addresses, deadline=104.0)
            self.assertEqual(response.read(2), b'ok'); response.close()
        self.assertEqual(attempts, [((self.addresses[0], 80), 4.0), ((self.addresses[1], 80), 1.0)])
        self.assertEqual(timer.call_args.args[0], 1.0)

    def test_expired_budget_stops_before_next_ip(self):
        import errno
        from unittest.mock import patch
        now = [100.0]
        def dial(target, timeout):
            now[0] = 105.0
            raise OSError(errno.EHOSTUNREACH, 'unreachable')
        with patch('adapters.link_intake.fetch.time.monotonic', side_effect=lambda: now[0]), \
             patch('adapters.link_intake.fetch.socket.create_connection', side_effect=dial) as connect:
            with self.assertRaisesRegex(FetchError, 'request_deadline'):
                PinnedHTTPTransport().open('http://example.org/a', self.addresses, deadline=104.0)
        self.assertEqual(connect.call_count, 1)

    def test_non_route_tcp_failures_do_not_try_another_ip(self):
        import errno
        from unittest.mock import patch
        for code in (errno.ECONNREFUSED, errno.ETIMEDOUT, errno.EACCES, errno.ECONNRESET):
            error = OSError(code, 'no retry')
            with self.subTest(errno=code), \
                 patch('adapters.link_intake.fetch.socket.create_connection', side_effect=error) as dial:
                with self.assertRaises(OSError) as caught:
                    PinnedHTTPTransport().open('http://example.org/a', self.addresses)
            self.assertIs(caught.exception, error); self.assertEqual(dial.call_count, 1)

    def test_tls_certificate_or_route_shaped_tls_failure_never_retries_tcp(self):
        import errno, ssl
        from unittest.mock import patch, MagicMock
        for error in (ssl.SSLCertVerificationError(1, 'certificate rejected'),
                      OSError(errno.ENETUNREACH, 'TLS stage is not TCP fallback')):
            sock = _PinnedSocket(); context = MagicMock(); context.wrap_socket.return_value = sock
            sock.do_handshake = lambda: (_ for _ in ()).throw(error)
            with self.subTest(error=type(error).__name__), \
                 patch('adapters.link_intake.fetch.socket.create_connection', return_value=sock) as dial, \
                 patch('adapters.link_intake.fetch.ssl.create_default_context', return_value=context):
                with self.assertRaises(type(error)) as caught:
                    PinnedHTTPTransport().open('https://example.org/a', self.addresses)
            self.assertIs(caught.exception, error); self.assertEqual(dial.call_count, 1)
            self.assertTrue(sock.closed)

    def test_http_rejection_never_dials_other_ip(self):
        from unittest.mock import patch
        for status in (403, 429):
            sock = _PinnedSocket(status)
            with self.subTest(status=status), \
                 patch('adapters.link_intake.fetch.socket.create_connection', return_value=sock) as dial:
                response = PinnedHTTPTransport().open('http://example.org/a', self.addresses)
                self.assertEqual(response.status, status); response.close()
            self.assertEqual(dial.call_count, 1)

    def test_all_routes_unreachable_returns_last_tcp_error(self):
        import errno
        from unittest.mock import patch
        errors = [OSError(errno.ENETUNREACH, 'first'), OSError(errno.EHOSTUNREACH, 'last')]
        with patch('adapters.link_intake.fetch.socket.create_connection', side_effect=errors) as dial:
            with self.assertRaises(OSError) as caught:
                PinnedHTTPTransport().open('http://example.org/a', self.addresses)
        self.assertIs(caught.exception, errors[-1]); self.assertEqual(dial.call_count, 2)

    def test_secure_fetcher_resolves_once_and_streams_from_same_validated_dns_batch(self):
        import errno
        from unittest.mock import patch, Mock
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw); resolver = Mock(return_value=self.addresses); sock = _PinnedSocket(content=PDF)
            fetcher = SecureFetcher(root, resolver=resolver, transport=PinnedHTTPTransport(),
                clock=lambda: datetime(2026, 10, 7, 0, 1, tzinfo=timezone.utc))
            with patch('adapters.link_intake.fetch.socket.create_connection',
                       side_effect=[OSError(errno.EHOSTUNREACH, 'unreachable'), sock]) as dial, \
                 patch('adapters.link_intake.fetch.ssl.create_default_context') as context:
                context.return_value.wrap_socket.return_value = sock
                stage = fetcher.fetch(resolution().candidates[0], 'https://example.org/a')
            self.assertEqual((root/stage.name).read_bytes(), PDF)
            resolver.assert_called_once_with('example.org', 443)
            self.assertEqual([call.args[0] for call in dial.call_args_list],
                             [(ip, 443) for ip in self.addresses])
            fetcher.discard(stage)

    def test_real_local_http_after_simulated_ipv6_route_failure(self):
        import errno, http.server, socket, threading, time
        from unittest.mock import patch
        observed = []
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                observed.append((self.path, self.headers['Host']))
                self.send_response(200); self.send_header('Content-Length', str(len(PDF)))
                self.end_headers(); self.wfile.write(PDF)
            def log_message(self, *args): pass
        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        port = server.server_port; native_dial = socket.create_connection; attempted = []
        def dial(target, timeout):
            attempted.append(target)
            if target[0] == '2001:db8::1':
                raise OSError(errno.ENETUNREACH, 'simulated fixture IPv6 route')
            # Keep the production URL/port policy intact; this test-only dial
            # routes the loopback attempt to the ephemeral fixture listener.
            return native_dial((target[0], port), timeout=timeout)
        try:
            with patch('adapters.link_intake.fetch.socket.create_connection', side_effect=dial):
                response = PinnedHTTPTransport().open('http://fixture.invalid/original',
                    ('2001:db8::1', '127.0.0.1'), deadline=time.monotonic()+2)
                try:
                    self.assertEqual(response.status, 200)
                    body = b''
                    while chunk := response.read(65536): body += chunk
                    self.assertEqual(body, PDF)
                finally: response.close()
            self.assertEqual(attempted, [('2001:db8::1', 80), ('127.0.0.1', 80)])
            self.assertEqual(observed, [('/original', 'fixture.invalid')])
        finally:
            server.shutdown(); server.server_close(); thread.join(2)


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

# Parse exact serialized HTTP headers with the production response adapter.
# No network, automatic Content-Type, leaf import or private path is involved.
def _wire_response(body, headers=(), status=200):
    import http.client
    from adapters.link_intake.fetch import _Response
    raw = ('HTTP/1.1 %d Fixture\r\n' % status).encode('ascii')
    raw += b''.join((key+': '+value+'\r\n').encode('ascii') for key,value in headers)
    raw += ('Content-Length: %d\r\n\r\n' % len(body)).encode('ascii') + body
    class WireSocket:
        def makefile(self, mode): return io.BytesIO(raw)
    class Connection:
        closed = False
        def close(self): self.closed = True
    response = http.client.HTTPResponse(WireSocket())
    response.begin()
    return _Response(response, Connection())

class _WireTransport:
    def __init__(self, responses): self.responses=list(responses); self.calls=[]
    def open(self, url, addresses):
        self.calls.append((url,tuple(addresses)))
        body,headers,status=self.responses.pop(0)
        return _wire_response(body,headers,status)

HTML = b'<!doctype html><html><body>Original \xe2\x82\xac</body></html>'

class RepresentationFetchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.clock=lambda:datetime(2026,10,7,0,1,tzinfo=timezone.utc)
        self.candidate=resolution().candidates[0]
    fetcher = FetchTests.fetcher

    def stage(self, body=HTML, headers=()):
        fetcher=SecureFetcher(self.root,resolver=lambda h,p:['93.184.216.34'],
            transport=_WireTransport([(body,headers,200)]),clock=self.clock)
        return fetcher,fetcher.fetch(self.candidate,'https://example.org/original')

    def test_final_wire_metadata_and_old_constructor_compatibility(self):
        from adapters.link_intake.fetch import VerifiedStage
        fetcher,stage=self.stage(headers=[('Content-Type','Text/HTML; charset="UTF-8"'),
                                         ('content-type','text/html; CHARSET=utf-8')])
        self.assertEqual(stage.response_media_type,'text/html')
        legacy=VerifiedStage(stage.name,stage.sha256,stage.bytes,stage.fingerprint,stage.fetched_at)
        self.assertIsNone(legacy.response_media_type)
        fetcher.verify_representation(legacy,'text/html')
        fetcher.discard(stage)
        fetcher,stage=self.stage()
        self.assertIsNone(stage.response_media_type)
        fetcher.verify_representation(stage,'text/html')

    def test_contradictory_and_malformed_actual_header_lists_are_sanitized(self):
        cases=[ [('Content-Type','text/html'),('Content-Type','application/json')],
                [('Content-Type','text/html; charset=utf-8'),('Content-Type','text/html; charset=latin1')],
                [('Content-Type','text/html; charset=')], [('Content-Type','text/html, application/json')],
                [('Content-Type','text/html; secret="unterminated')], [('Content-Type','')],
                [('Content-Type','secret-'+('x'*4097))] ]
        for headers in cases:
            with self.subTest(case=cases.index(headers)),self.assertRaises(FetchError) as caught:
                self.stage(headers=headers)
            self.assertEqual(str(caught.exception),'response_media_type_invalid')
            self.assertIsNone(caught.exception.http_status)
            self.assertFalse(list(self.root.iterdir()))

    def test_redirect_mime_does_not_replace_final_metadata_or_http_failure(self):
        fetcher=SecureFetcher(self.root,resolver=lambda h,p:['93.184.216.34'],clock=self.clock,
            transport=_WireTransport([(b'',[('Location','/next'),('Content-Type','application/json')],302),
                                      (HTML,[],200)]))
        stage=fetcher.fetch(self.candidate,'https://example.org/original')
        self.assertIsNone(stage.response_media_type)
        fetcher.verify_representation(stage,'text/html'); fetcher.discard(stage)
        fetcher.transport=_WireTransport([(b'secret',[('Content-Type','broken secret')],403)])
        with self.assertRaises(FetchError) as caught:
            fetcher.fetch(self.candidate,'https://example.org/original')
        self.assertEqual(caught.exception.http_status,403)
        self.assertEqual(str(caught.exception),'http_failed')
        self.assertFalse(list(self.root.iterdir()))

    def test_json_with_honest_lying_and_truly_absent_wire_type_is_not_html(self):
        for headers in ([('Content-Type','application/json')],[('Content-Type','text/html')],[]):
            fetcher,stage=self.stage(b'{"secret":"raw locator and body"}',headers)
            with self.subTest(headers=headers),self.assertRaises(FetchError) as caught:
                fetcher.verify_representation(stage,'text/html')
            self.assertEqual(str(caught.exception),'representation_mismatch')
            self.assertIsNone(caught.exception.http_status)
            fetcher.discard(stage)

    def test_html_header_disagreement_never_relabels_real_html(self):
        fetcher,stage=self.stage(headers=[('Content-Type','application/json')])
        with self.assertRaisesRegex(FetchError,'representation_mismatch'):
            fetcher.verify_representation(stage,'text/html')
        self.assertEqual(stage.response_media_type,'application/json')
        self.assertEqual((fetcher.root/stage.name).read_bytes(),HTML)

    def test_true_html_tokens_bom_and_full_utf8_are_required(self):
        positives=[HTML,b'\xef\xbb\xbf \r\n<HTML><body>ok</body></HTML>',b'<head>ok</head>',b'<body>ok</body>']
        negatives=[b'<htmlish>fake',b'<!doctype htmlish>fake',b'"<html>wrapped"',
                   b'\xef\xbb<html>badbom',b' '*4096+HTML,HTML+b'\xff',HTML+b'\x00',b'<html\x0b>bad']
        for body in positives:
            fetcher,stage=self.stage(body); fetcher.verify_representation(stage,'text/html'); fetcher.discard(stage)
        for body in negatives:
            fetcher,stage=self.stage(body)
            with self.subTest(case=negatives.index(body)),self.assertRaisesRegex(FetchError,'representation_mismatch'):
                fetcher.verify_representation(stage,'text/html')
            fetcher.discard(stage)

    def test_split_utf8_and_bounded_stream_reads(self):
        from unittest.mock import patch
        import os
        body=b'<html>'+b'x'*(65535-6)+b'\xe2\x82\xac'+b'</html>'
        fetcher,stage=self.stage(body)
        original=os.read; sizes=[]
        def read(fd,size): sizes.append(size); return original(fd,size)
        with patch('adapters.link_intake.fetch.os.read',side_effect=read):
            fetcher.verify_representation(stage,'text/html')
        self.assertTrue(sizes); self.assertTrue(all(0<size<=65536 for size in sizes))
        self.assertEqual(stage.sha256,__import__('hashlib').sha256(body).hexdigest())

    def test_non_html_binary_is_not_decoded_or_header_relabelled(self):
        body=b'\x89PNG\r\n\x1a\n\xff\x00binary'
        fetcher,stage=self.stage(body,[('Content-Type','application/octet-stream')])
        fetcher.verify_representation(stage,'image/png')
        self.assertEqual((fetcher.root/stage.name).read_bytes(),body)

    def test_stage_metadata_is_revalidated_without_coercion_or_secret_leak(self):
        from dataclasses import replace
        class Text(str): pass
        fetcher,stage=self.stage()
        for value in (True,{},[],Text('text/html'),'text/html; secret=token','RAW SECRET'):
            with self.subTest(kind=type(value).__name__),self.assertRaises(FetchError) as caught:
                fetcher.verify_representation(replace(stage,response_media_type=value),'text/html')
            self.assertEqual(str(caught.exception),'representation_mismatch')
        for expected in (True,None,{},Text('text/html'),'TEXT/HTML','text/html; charset=utf-8'):
            with self.assertRaises(FetchError): fetcher.verify_representation(stage,expected)

    def test_changed_file_size_hash_and_cleanup_race_preserve_changed_path(self):
        from dataclasses import replace
        from unittest.mock import patch
        fetcher,stage=self.stage()
        with self.assertRaises(FetchError):
            fetcher.verify_representation(replace(stage,bytes=stage.bytes+1),'text/html')
        path=fetcher.root/stage.name; path.write_bytes(HTML+b'changed')
        with self.assertRaises(FetchError): fetcher.verify_representation(stage,'text/html')
        with self.assertRaises(FetchError): fetcher.discard(stage)
        self.assertTrue(path.exists())
        path.unlink()
        fetcher,stage=self.stage()
        original=fetcher.verify
        def race(value): original(value); (fetcher.root/value.name).write_bytes(b'changed after verification')
        with patch.object(fetcher,'verify',side_effect=race),self.assertRaises(FetchError): fetcher.discard(stage)
        self.assertEqual((fetcher.root/stage.name).read_bytes(),b'changed after verification')

    def test_genuine_login_deleted_or_truncated_html_is_only_representation(self):
        for body in (b'<html><body>login</body></html>',b'<html><body>deleted</body></html>',b'<html><body>truncated'):
            fetcher,stage=self.stage(body); fetcher.verify_representation(stage,'text/html'); fetcher.discard(stage)
