"""Actual stdlib HTTP and default factory, loopback only via trusted test seam.

The seam rewrites the socket destination and emulates the pinned public peer;
it is never exposed as model input or enabled on the production NativeHTTP.
No provider API or native provider implementation is mocked.
"""
import asyncio
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from adapters.p34_host.http import PinnedTransport, PublicHTTP
from adapters.search_evidence.tests.fakes import host

ENDPOINTS = ('https://api.openalex.org/works', 'https://api.crossref.org/works')
HEADERS = {'Accept': 'application/json', 'User-Agent': 'AssistHub-SearchEvidence/1.0'}
FIXTURES = Path(__file__).parent / 'fixtures' / 'academic'


def native():
    return importlib.import_module('adapters.search_evidence.providers.native_http')


class LocalServer:
    def __init__(self, *, body=b'{"value":1}', status=200, headers=None, delay=0, raw=None, drip=False):
        self.body, self.status, self.extra = body, status, headers or {}
        self.delay, self.raw, self.drip = delay, raw, drip
        self.calls = []
        state = self
        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def log_message(self, *args):
                pass
            def do_GET(self):
                state.calls.append({'method': 'GET', 'path': self.path, 'headers': dict(self.headers)})
                time.sleep(state.delay)
                try:
                    if state.raw is not None:
                        self.wfile.write(state.raw)
                        self.wfile.flush()
                        self.close_connection = True
                        return
                    body = state.body(self.path) if callable(state.body) else state.body
                    self.send_response(state.status)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(body)))
                    for k, v in state.extra.items():
                        self.send_header(k, v)
                    self.end_headers()
                    if state.drip:
                        for byte in body:
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            time.sleep(.02)
                    else:
                        self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
        class QuietServer(ThreadingHTTPServer):
            daemon_threads = True
            def handle_error(self, *args):
                pass
        self.server = QuietServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=.01), daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)


class LocalWire:
    def __init__(self, server, *, peer='8.8.8.8'):
        self.server, self.peer = server, peer
        self.calls = []
        self.responses = []

    def open(self, url, *, pinned_ips, deadline, headers=None):
        self.calls.append({'url': url, 'pins': pinned_ips, 'headers': headers})
        parsed = urlsplit(url)
        assert parsed.scheme == 'https' and parsed.hostname in ('api.openalex.org', 'api.crossref.org')
        assert tuple(pinned_ips) == ('8.8.8.8',)
        # Trusted deterministic connection seam: reuse the actual socket/parser/
        # framing/watchdog code against loopback, then emulate its public peer.
        local = 'http://127.0.0.1:' + str(self.server.server.server_port) + parsed.path + '?' + parsed.query
        reply = PinnedTransport().open(local, pinned_ips=('127.0.0.1',), deadline=deadline, headers=headers)
        reply.peer_ip = self.peer
        self.responses.append(reply)
        return reply


class NativeHTTPTests(unittest.IsolatedAsyncioTestCase):
    def server(self, **kwargs):
        s = LocalServer(**kwargs)
        self.addCleanup(s.close)
        return s

    def port(self, provider='openalex', *, server=None, ips=('8.8.8.8',), peer='8.8.8.8'):
        s = server or self.server()
        wire = LocalWire(s, peer=peer)
        resolutions = []
        def resolver(hostname, port, *, deadline):
            resolutions.append((hostname, port))
            return ips
        p = native().NativeHTTP(provider, transport=wire, resolver=resolver)
        return p, s, wire, resolutions

    async def get(self, port, *, url=ENDPOINTS[0], params=None, headers=None, timeout_s=1, max_bytes=200000):
        if params is None:
            params = {'search': 'synthetic & query /? http://127.0.0.1', 'cursor': 'next+/=', 'per-page': 2}
        return await port.get(url, params=params, headers=HEADERS if headers is None else headers,
                              timeout_s=timeout_s, max_bytes=max_bytes)

    async def test_real_get_encodes_params_and_preserves_bounds_without_auth_or_proxy(self):
        p, s, wire, dns = self.port()
        with patch.dict('os.environ', {'HTTPS_PROXY': 'http://127.0.0.1:1', 'HTTP_PROXY': 'http://127.0.0.1:1'}):
            response = await self.get(p)
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.body), {'value': 1})
        self.assertEqual(dns, [('api.openalex.org', 443)])
        self.assertEqual(len(wire.calls), 1)
        path = urlsplit(s.calls[0]['path'])
        self.assertEqual(path.path, '/works')
        self.assertEqual(parse_qs(path.query)['search'], ['synthetic & query /? http://127.0.0.1'])
        self.assertEqual(parse_qs(path.query)['cursor'], ['next+/='])
        self.assertEqual(s.calls[0]['headers']['Accept-Encoding'], 'identity')
        self.assertFalse({'authorization', 'proxy-authorization', 'cookie'} & {k.lower() for k in s.calls[0]['headers']})
        self.assertIsNone(wire.responses[0].connection.sock)

    async def test_default_constructor_uses_real_bounded_runtime_without_io(self):
        with patch('socket.socket.connect', side_effect=AssertionError('constructor network')):
            p = native().NativeHTTP('openalex')
        self.assertIsInstance(p.http, PublicHTTP)
        self.assertIsInstance(p.http.transport, PinnedTransport)
        self.assertTrue(callable(p.http.resolver))

    async def test_factory_mcp_real_native_providers_and_wire_preserve_occurrences(self):
        from adapters.search_evidence import mcp_server as m
        oa = json.loads((FIXTURES/'openalex.json').read_text())
        oa['meta']['next_cursor'] = None
        cr = json.loads((FIXTURES/'crossref.json').read_text())
        def body(path):
            payload = oa if 'search=' in path else cr
            return json.dumps(payload).encode()
        s = self.server(body=body)
        wires = []
        def transport():
            wire = LocalWire(s)
            wires.append(wire)
            return wire
        # Omitted ports use actual NativeHTTP defaults; only its trusted socket/
        # DNS construction seam is redirected. Providers/service/MCP are real.
        with patch.object(native(), 'PinnedTransport', side_effect=transport), \
             patch.object(native(), 'resolve', return_value=['8.8.8.8']):
            ctx = host(requests=3)
            ctx['scope'] = {'access': 'public'}
            reply = await asyncio.to_thread(m.call_tool, 'search_sources',
                {'query': 'synthetic', 'mode': 'coverage'}, host_ctx=ctx)
        self.assertEqual(reply['capability_outcome'], 'partial')  # DDG uninjected gap
        data = reply['data']['capability_result']['data']
        self.assertEqual([c['provider'] for c in data['candidates']], ['openalex', 'crossref'])
        self.assertEqual([o['provider'] for o in data['occurrences']], ['openalex', 'crossref'])
        self.assertEqual(len(s.calls), 2)
        self.assertEqual([len(w.calls) for w in wires], [1, 1])
        self.assertFalse(data['body_read'])
        for row in data['occurrences']:
            self.assertEqual(row['page_or_cursor'], '*')
            self.assertEqual(row['rank'], 1)
            self.assertTrue(row['observed_at'])
            self.assertEqual(len(row['query_digest']), 64)
        self.assertEqual(reply['data']['capability_result']['evidence_refs'], [])

    async def test_wrong_endpoint_variants_rejected_before_dns_or_connection(self):
        p, s, wire, dns = self.port()
        for endpoint in ('http://api.openalex.org/works', 'https://127.0.0.1/works', ENDPOINTS[1],
                         ENDPOINTS[0]+'?search=x', ENDPOINTS[0]+'/', 'https://api.openalex.org:443/works',
                         'https://user@api.openalex.org/works', 'https://api.openalex.org.evil.org/works'):
            with self.subTest(endpoint=endpoint), self.assertRaises(native().NativeHTTPError):
                await self.get(p, url=endpoint)
        self.assertEqual((wire.calls, dns, s.calls), ([], [], []))

    async def test_crossref_port_bound_to_its_own_endpoint_and_params(self):
        p, s, wire, dns = self.port('crossref')
        response = await self.get(p, url=ENDPOINTS[1], params={'query': 'synthetic', 'cursor': '*', 'rows': 3})
        self.assertEqual(response.status, 200)
        self.assertEqual(dns, [('api.crossref.org', 443)])
        self.assertEqual(parse_qs(urlsplit(s.calls[0]['path']).query)['rows'], ['3'])

    async def test_private_mixed_dns_and_mapped_addresses_refused_before_wire(self):
        for ips in (('127.0.0.1',), ('8.8.8.8', '10.0.0.1'), ('::ffff:8.8.8.8',), ('169.254.169.254',)):
            p, s, wire, dns = self.port(ips=ips)
            with self.subTest(ips=ips), self.assertRaises(native().NativeHTTPError) as error:
                await self.get(p)
            self.assertEqual(error.exception.code, 'unsafe_address')
            self.assertEqual(wire.calls, [])

    async def test_peer_mismatch_and_redirect_never_follow(self):
        p, s, wire, dns = self.port(peer='1.1.1.1')
        with self.assertRaises(native().NativeHTTPError) as error:
            await self.get(p)
        self.assertEqual(error.exception.code, 'peer_mismatch')
        self.assertIsNone(wire.responses[0].connection.sock)
        s = self.server(status=302, headers={'Location': 'http://127.0.0.1/secret'})
        p, s, wire, dns = self.port(server=s)
        with self.assertRaises(native().NativeHTTPError) as error:
            await self.get(p)
        self.assertEqual(error.exception.code, 'redirect_blocked')
        self.assertEqual(len(s.calls), 1)

    async def test_credentials_headers_and_extra_params_cannot_reach_wire(self):
        p, s, wire, dns = self.port()
        for headers in ({'Authorization':'secret'}, {'Cookie':'secret'}, {'Host':'127.0.0.1'},
                        {'Accept':'application/json\r\nHost: localhost'}, {'User-Agent': 7}):
            with self.subTest(headers=headers), self.assertRaises(native().NativeHTTPError):
                await self.get(p, headers=headers)
        for params in ({'search':'x','cursor':'*','per-page':1,'api_key':'secret'},
                       {'search':'x','cursor':{'endpoint':'http://127.0.0.1'},'per-page':1},
                       {'search':'x','cursor':'*','per-page':True}):
            with self.subTest(params=params), self.assertRaises(native().NativeHTTPError):
                await self.get(p, params=params)
        self.assertEqual((wire.calls, dns), ([], []))

    async def test_invalid_limits_reject_before_dns(self):
        p, s, wire, dns = self.port()
        for options in ({'timeout_s':True}, {'timeout_s':float('nan')}, {'timeout_s':31},
                        {'max_bytes':True}, {'max_bytes':0}, {'max_bytes':200001}):
            with self.subTest(options=options), self.assertRaises(native().NativeHTTPError):
                await self.get(p, **options)
        self.assertEqual((wire.calls, dns), ([], []))

    async def test_declared_and_streamed_body_limit(self):
        for raw in (None, b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\n\r\nA\r\n0123456789\r\n0\r\n\r\n'):
            s = self.server(body=b'0123456789', raw=raw)
            p, s, wire, dns = self.port(server=s)
            with self.assertRaises(native().NativeHTTPError) as error:
                await self.get(p, max_bytes=5)
            self.assertEqual(error.exception.code, 'body_limit')
            if wire.responses:
                self.assertIsNone(wire.responses[0].connection.sock)

    async def test_encoded_ambiguous_duplicate_truncated_and_unframed_replies_are_errors(self):
        raws = [b'HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n{}',
                b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}',
                b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n{}',
                b'HTTP/1.1 200 OK\r\n\r\n{}']
        for raw in raws:
            p, s, wire, dns = self.port(server=self.server(raw=raw))
            with self.assertRaises(native().NativeHTTPError):
                await self.get(p)
        p, s, wire, dns = self.port(server=self.server(headers={'Content-Encoding':'gzip'}))
        with self.assertRaises(native().NativeHTTPError):
            await self.get(p)

    async def test_absolute_deadline_includes_delayed_headers_and_slow_drip_body(self):
        for s in (self.server(delay=.2), self.server(body=b'0123456789', drip=True)):
            p, s, wire, dns = self.port(server=s)
            with self.assertRaises(TimeoutError):
                await self.get(p, timeout_s=.06)
            # Test the sync transport's watchdog, not only asyncio.wait_for.
            await asyncio.sleep(.02)
            if wire.responses:
                self.assertIsNone(wire.responses[0].connection.sock)

    async def test_real_provider_http_errors_classified_without_error_body_leak(self):
        from adapters.search_evidence.providers.openalex import OpenAlexProvider
        for status, expected in ((401,'needs_authorization'),(403,'needs_authorization'),
                                 (429,'rate_limited'),(503,'http_error')):
            p, s, wire, dns = self.port(server=self.server(status=status, body=b'private error token'))
            reply = await OpenAlexProvider(p).search('synthetic', {'access':'public'}, None, host()['budget'])
            self.assertEqual(reply.gaps[0]['code'], expected)
            self.assertNotIn('private error token', str(reply.to_dict()))
            self.assertEqual(len(s.calls), 1)

    async def test_real_wire_body_limit_redirect_timeout_and_malformed_json_propagate(self):
        from adapters.search_evidence.providers.openalex import OpenAlexProvider
        cases = [(self.server(body=b'x'*200001), 'body_limit', {}),
                 (self.server(status=302,headers={'Location':'http://127.0.0.1/x'}), 'redirect_blocked', {}),
                 (self.server(delay=.2), 'timeout', {'timeout_s':.04}),
                 (self.server(body=b'not json'), 'response_invalid', {})]
        for s, expected, options in cases:
            p, s, wire, dns = self.port(server=s)
            reply = await OpenAlexProvider(p).search('synthetic', {'access':'public'}, None,
                dict(host()['budget'], **options))
            self.assertEqual(reply.status, 'unavailable')
            self.assertEqual(reply.gaps[0]['code'], expected)

    async def test_budget_cancel_and_unbound_runtime_factory_never_start_connections(self):
        from adapters.search_evidence import mcp_server as m
        s = self.server()
        wire = LocalWire(s)
        with patch.object(native(), 'PinnedTransport', return_value=wire), \
             patch.object(native(), 'resolve', return_value=['8.8.8.8']) as resolver:
            for ctx in ({}, host(requests=0), host(cancel=asyncio.Event())):
                if ctx.get('cancel') is not None:
                    ctx['cancel'].set()
                await asyncio.to_thread(m.call_tool, 'search_sources', {'query':'synthetic','mode':'coverage'}, host_ctx=ctx)
        self.assertEqual((wire.calls, s.calls), ([], []))
        resolver.assert_not_called()

    async def test_cancel_after_native_reply_stops_next_default_port(self):
        from adapters.search_evidence import mcp_server as m
        from adapters.search_evidence.service import SearchService
        event = asyncio.Event()
        payload = json.loads((FIXTURES/'openalex.json').read_text())
        payload['meta']['next_cursor'] = None
        def body(path):
            event.set()
            return json.dumps(payload).encode()
        s = self.server(body=body)
        wires = []
        def transport():
            wire = LocalWire(s)
            wires.append(wire)
            return wire
        with patch.object(native(), 'PinnedTransport', side_effect=transport), \
             patch.object(native(), 'resolve', return_value=['8.8.8.8']):
            providers = m.default_providers({})[1:]
            ctx = host(providers, requests=2, cancel=event)
            ctx['scope'] = {'access':'public'}
            reply = await SearchService(providers).search('synthetic',None,None,None,host_ctx=ctx,mode='coverage')
        self.assertEqual(reply.status, 'partial')
        self.assertEqual([len(w.calls) for w in wires], [1,0])
        self.assertEqual(len(s.calls), 1)

    async def test_default_dns_child_is_isolated_no_bytecode_closed_stdin_and_bounded(self):
        from types import SimpleNamespace
        import subprocess
        import sys
        with patch('subprocess.run', return_value=SimpleNamespace(stdout=b'["8.8.8.8"]')) as run:
            values = native().resolve('api.openalex.org', 443, deadline=time.monotonic()+1)
        self.assertEqual(values, ['8.8.8.8'])
        argv = run.call_args.args[0]
        self.assertEqual(argv[0], sys.executable)
        self.assertIn('-I', argv)
        self.assertIn('-B', argv)
        self.assertEqual(run.call_args.kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs['env'], {})
        self.assertTrue(0 < run.call_args.kwargs['timeout'] <= 1)

    async def test_dns_timeout_and_expired_executor_work_start_no_wire(self):
        import subprocess
        with patch('subprocess.run', side_effect=subprocess.TimeoutExpired(['python'], .01)):
            with self.assertRaises(TimeoutError):
                native().resolve('api.openalex.org',443,deadline=time.monotonic()+1)
        p, s, wire, dns = self.port()
        with self.assertRaises(TimeoutError):
            p._get(ENDPOINTS[0]+'?search=x&cursor=*&per-page=1', HEADERS, 10, time.monotonic()-1)
        self.assertEqual((wire.calls,dns),( [], []))

    async def test_default_factory_authorization_failures_stay_actionable(self):
        from adapters.search_evidence import mcp_server as m
        s = self.server(status=401, body=b'private authorization error')
        with patch.object(native(), 'PinnedTransport', side_effect=lambda: LocalWire(s)), \
             patch.object(native(), 'resolve', return_value=['8.8.8.8']):
            ctx = host(requests=3)
            ctx['scope'] = {'access':'public'}
            reply = await asyncio.to_thread(m.call_tool, 'search_sources',
                {'query':'synthetic','mode':'coverage'}, host_ctx=ctx)
        self.assertEqual(reply['capability_outcome'], 'needs_authorization')
        self.assertEqual(reply['error']['code'], 'needs_authorization')
        self.assertNotIn('private authorization error', str(reply))
        self.assertEqual(len(s.calls), 2)

    async def test_real_isolated_dns_subprocess_resolves_only_local_fixture_hostname(self):
        # No public DNS/API query: validates execution of the -I -B helper itself.
        import ipaddress
        values = await asyncio.to_thread(native().resolve, 'localhost', 80, deadline=time.monotonic()+3)
        self.assertTrue(values)
        self.assertTrue(all(ipaddress.ip_address(ip).is_loopback for ip in values))
