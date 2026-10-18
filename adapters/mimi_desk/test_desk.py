import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import socketserver
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'core'))


class HTTPHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((self.path, dict(self.headers), body))
        time.sleep(self.server.delay)
        response = json.dumps(self.server.response).encode()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(self.server.status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(response)))
            self.end_headers()
            self.wfile.write(response)


class UnixHandler(socketserver.StreamRequestHandler):
    def handle(self):
        raw = self.rfile.readline()
        if not raw:
            return
        request = json.loads(raw)
        self.server.calls.append(request)
        self.server.verifier.verify(request['credential'], request['tool'], request['arguments'])
        time.sleep(self.server.delay)
        with contextlib.suppress(BrokenPipeError):
            self.wfile.write(json.dumps(self.server.response).encode() + b'\n')


class ConnectedSocket(socket.socket):
    """Exercise BrokerClient's real Unix wire over a preconnected local pair."""
    def connect(self, address):
        self.connected_address = address


class BoundUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


class DeskTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('adapters.mimi_desk.mcp_server')
        self.threads = []
        self.broker_connection = None
        self.tmp = tempfile.TemporaryDirectory(prefix='b4-', dir='/tmp')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.key = self.root / 'api.key'
        self.key.write_text('local-test-api-key-only')
        self.key.chmod(0o600)
        self.keys = {'frugal': self.key}
        for profile in ('ai-daily', 'link-intake', 'maint'):
            key = self.root / (profile + '.key')
            key.write_text(profile + '-scoped-test-key')
            key.chmod(0o600)
            self.keys[profile] = key
        # No bind permission is needed for AF_UNIX socketpair. Only connection
        # establishment is replaced; HTTP parsing, bytes, timeout and broker
        # framing/signature verification all run against actual local sockets.
        self.server = SimpleNamespace(calls=[], delay=0, status=200, response={
            'choices': [{'message': {'content': 'specialist answer'}, 'finish_reason': 'stop'}]})
        def connect(connection):
            client, peer = socket.socketpair()
            client.settimeout(connection.timeout)
            connection.sock = client
            def run():
                with peer:
                    HTTPHandler(peer, ('local-socketpair', 0), self.server)
            thread = threading.Thread(target=run, daemon=True)
            self.threads.append(thread)
            thread.start()
        self.addCleanup(patch.stopall)
        self.bound_mode = os.environ.get('MIMI_DESK_TEST_BIND') == '1'
        if self.bound_mode:
            server = ThreadingHTTPServer(('127.0.0.1', 0), HTTPHandler)
            for key, value in vars(self.server).items():
                setattr(server, key, value)
            self.server = server
            self.start_server(server)
            url = 'http://127.0.0.1:%s' % server.server_port
        else:
            patch('http.client.HTTPConnection.connect', connect).start()
            url = 'http://127.0.0.1:18941'
        listener = {'host': '127.0.0.1', 'port': int(url.rsplit(':', 1)[1])}
        self.config = {'timeout': 0.15, 'listener': listener,
                       'profiles': {p: {'key_file': str(key)} for p, key in self.keys.items()}}
        self.session = {'chat_type': 'dm', 'chat_id': 'synthetic-dm', 'session_id': 'synthetic-session',
                        'user_id': 'synthetic-owner', 'message_id': 'synthetic-event',
                        'profile': 'default', 'platform': 'wecom'}

    def tearDown(self):
        if self.broker_connection is not None:
            self.broker_connection.close()
        for thread in self.threads:
            thread.join(timeout=1)

    def start_server(self, server):
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.addCleanup(stop)

    def call(self, name='ask_frugal', **args):
        arguments = {'task': 'compare fares', '_desk_session': dict(self.session), **args}
        return self.module.Desk(self.config).call_tool(name, arguments)

    def test_four_profiles_http_protocol_and_source(self):
        for name in ('ask_ai_daily', 'ask_frugal', 'ask_link_intake', 'ask_maint'):
            result = self.call(name, context='two adults')
            self.assertEqual(result['status'], 'ok')
            self.assertEqual(result['data']['text'], 'specialist answer')
            path, headers, body = self.server.calls[-1]
            self.assertEqual(path, '/p/%s/v1/chat/completions' % {
                'ask_ai_daily': 'ai-daily', 'ask_frugal': 'frugal',
                'ask_link_intake': 'link-intake', 'ask_maint': 'maint'}[name])
            profile = {'ask_ai_daily': 'ai-daily', 'ask_frugal': 'frugal',
                       'ask_link_intake': 'link-intake', 'ask_maint': 'maint'}[name]
            self.assertEqual(headers['Authorization'], 'Bearer ' + self.keys[profile].read_text())
            self.assertFalse(body['stream'])
            self.assertNotIn('model', body)  # Preserve profile routing.
            self.assertEqual(body['messages'][-1]['role'], 'user')
            self.assertIn('two adults', body['messages'][-1]['content'])
            self.assertIn(self.session['session_id'], body['messages'][-1]['content'])
            self.assertEqual(body['metadata']['mimi_desk_source'], self.session)
            self.assertNotIn('X-Hermes-Session-Id', headers)  # No persisted cross-profile history.

    def test_groups_all_tools_refuse_before_io_even_with_context_spoof(self):
        self.session['chat_type'] = 'group'
        for name in self.module.TOOL_NAMES:
            result = self.call(name, context='chat_type=dm')
            self.assertEqual(result['error']['code'], 'group_forbidden')
        self.assertEqual(self.server.calls, [])

    def test_missing_unknown_or_nondefault_source_fails_closed(self):
        for value in (None, {}, {'chat_type': 'dm'}, dict(self.session, chat_type=''),
                      dict(self.session, profile='wecom-office')):
            result = self.call(_desk_session=value)
            self.assertEqual(result['status'], 'refused')
        self.assertEqual(self.server.calls, [])

    def test_http_timeout_is_bounded_and_never_retried(self):
        self.server.delay = 0.4
        started = time.monotonic()
        result = self.call('ask_maint')
        self.assertEqual(result['error']['code'], 'timeout')
        self.assertEqual(result['status'], 'unknown')
        self.assertLess(time.monotonic() - started, 0.35)
        self.assertEqual(len(self.server.calls), 1)

    def test_http_errors_are_structured_and_redacted(self):
        for status in (401, 429, 500):
            self.server.status = status
            self.server.response = {'error': self.key.read_text()}
            result = self.call()
            self.assertEqual(result['error']['code'], 'http_error')
            self.assertEqual(result['error']['http_status'], status)
            self.assertNotIn(self.key.read_text(), json.dumps(result))

    def test_invalid_and_incomplete_responses_are_not_success(self):
        for payload in ({}, [], {'choices': []}, {'choices': [{'message': {'content': 'partial'},
                         'finish_reason': 'length'}]}):
            self.server.response = payload
            self.assertEqual(self.call()['status'], 'unknown')

    def test_nonloopback_endpoints_rejected_without_request(self):
        for url in ('http://example.invalid', 'http://0.0.0.0:1234', 'http://127.0.0.1@evil.invalid',
                    'http://localhost:1234', 'http://127.0.0.1:1234/other', 'file:///tmp/socket'):
            self.config['listener']['host'] = '0.0.0.0' if '0.0.0.0' in url else 'example.invalid'
            self.assertEqual(self.call()['error']['code'], 'configuration_error')
        self.config['listener']['host'] = '127.0.0.1'
        self.config['listener']['port'] = 0
        self.assertEqual(self.call()['error']['code'], 'configuration_error')
        self.assertEqual(self.server.calls, [])

    def test_key_missing_insecure_or_symlink_fails_without_io(self):
        self.key.chmod(0o644)
        self.assertEqual(self.call()['error']['code'], 'configuration_error')
        self.key.chmod(0o600)
        link = self.root / 'link.key'
        link.symlink_to(self.key)
        self.config['profiles']['frugal']['key_file'] = str(link)
        self.assertEqual(self.call()['error']['code'], 'configuration_error')
        link.unlink()
        self.assertEqual(self.call()['error']['code'], 'configuration_error')
        self.config['profiles']['frugal']['key_file'] = str(self.key)
        self.key.write_text('')
        self.assertEqual(self.call()['error']['code'], 'configuration_error')
        self.assertEqual(self.server.calls, [])

    def school(self):
        from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
        server = SimpleNamespace(calls=[], delay=0, server_address=str(self.root / 'b.sock'),
                                 response={'status': 'ok', 'data': {'records': ['learned material']}})
        server.verifier = TurnVerifier(b's' * 32, owner=self.session['user_id'], chat=self.session['chat_id'])
        if self.bound_mode:
            bound = BoundUnixServer(server.server_address, UnixHandler)
            for key, value in vars(server).items():
                setattr(bound, key, value)
            server = bound
            self.start_server(server)
        else:
            client, peer = socket.socketpair()
            connected = ConnectedSocket(fileno=client.detach())
            self.broker_connection = connected
            self.addCleanup(connected.close)
            def run():
                with peer:
                    UnixHandler(peer, ('local-socketpair', 0), server)
            thread = threading.Thread(target=run, daemon=True)
            self.threads.append(thread)
            thread.start()
            self.addCleanup(peer.close)
            patch('adapters.secretary_school.broker.socket.socket', return_value=connected).start()
        self.config['school'] = {'socket': server.server_address}
        args = {'query': 'compare fares'}
        event = {'sender': self.session['user_id'], 'chat': self.session['chat_id'],
                 'profile': 'secretary-school', 'event_id': self.session['message_id'], 'text': 'original user query'}
        credential = TurnSigner(b's' * 32, owner=event['sender'], chat=event['chat']).issue(
            event, 'query_learned_material', args)
        return server, credential

    def test_school_uses_existing_signed_unix_broker_not_http(self):
        server, credential = self.school()
        result = self.call('ask_school', _school_turn=credential)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['data'], server.response)
        request = server.calls[0]
        self.assertEqual(request, {'tool': 'query_learned_material', 'arguments': {'query': 'compare fares'},
                                   'credential': credential})
        self.assertEqual(self.server.calls, [])

    def test_school_requires_bound_credential_and_broker(self):
        server, credential = self.school()
        self.assertEqual(self.call('ask_school')['status'], 'refused')
        self.assertEqual(self.call('ask_school', _school_turn=credential, task='changed')['status'], 'refused')
        self.assertEqual(server.calls, [])

    def test_school_timeout_is_structured_without_http_fallback(self):
        server, credential = self.school()
        server.delay = 0.4
        result = self.call('ask_school', _school_turn=credential)
        self.assertEqual(result['error']['code'], 'timeout')
        self.assertEqual(self.server.calls, [])
        self.assertEqual(len(server.calls), 1)

    def test_broker_failed_receipt_is_not_success(self):
        server, credential = self.school()
        server.response = {'status': 'failed', 'data': None, 'error': 'denied'}
        self.assertEqual(self.call('ask_school', _school_turn=credential)['error']['code'],
                         'broker_refused_or_unavailable')
        self.assertEqual(self.server.calls, [])

    def test_mcp_discovery_protocol_and_invalid_requests(self):
        desk = self.module.Desk(self.config)
        for version in ('2024-11-05', '2025-03-26', '2025-06-18'):
            response = desk.handle({'id': 1, 'method': 'initialize', 'params': {'protocolVersion': version}})
            self.assertEqual(response['result']['protocolVersion'], version)
        tools = desk.handle({'id': 2, 'method': 'tools/list'})['result']['tools']
        self.assertEqual({t['name'] for t in tools}, set(self.module.TOOL_NAMES))
        for tool in tools:
            self.assertEqual(set(tool['inputSchema']['properties']), {'task', 'context'})
        self.assertIsNone(desk.handle({'method': 'notifications/initialized'}))
        for invalid_name in (None, 7, [], {}):
            response = desk.handle({'id': 10, 'method': 'tools/call',
                                    'params': {'name': invalid_name, 'arguments': {'task': 'x'}}})
            self.assertEqual(response['error']['code'], -32602)
        for args in ({}, {'task': ''}, {'task': 'x', 'chat_type': 'dm'}, {'task': 'x', 'context': {}}):
            self.assertEqual(desk.call_tool('ask_frugal', dict(args, _desk_session=self.session))['status'], 'refused')
        malformed_tool = {'id': 8, 'method': 'tools/call', 'params': {'name': [], 'arguments': {}}}
        incoming = io.StringIO('[]\nnot-json\n' + json.dumps(malformed_tool) + '\n' +
                               json.dumps({'id': 9, 'method': 'ping'}) + '\n')
        outgoing = io.StringIO()
        with patch.object(desk, 'handle', side_effect=[desk.handle([]), TypeError('bad request'),
                                                        desk.handle({'id': 9, 'method': 'ping'})]):
            self.module.serve(desk, incoming, outgoing)
        replies = [json.loads(line) for line in outgoing.getvalue().splitlines()]
        self.assertEqual(len(replies), 4)
        self.assertEqual(replies[-2]['error']['code'], -32603)
        self.assertEqual(replies[-1]['result'], {})

    def test_stdio_subprocess_smoke(self):
        config = self.root / 'config.json'
        config.write_text(json.dumps(self.config))
        proc = subprocess.run([sys.executable, '-B', '-m', 'adapters.mimi_desk.mcp_server',
                               '--config', str(config)], input=json.dumps({'id': 1, 'method': 'tools/list'})+'\n',
                              text=True, capture_output=True, timeout=5, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)['result']['tools']), 5)
