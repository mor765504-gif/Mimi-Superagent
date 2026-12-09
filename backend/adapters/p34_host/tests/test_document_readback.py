"""Bounded readback regression tests; all credentials, state and wire data are synthetic."""
import hashlib
import http.client
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

from adapters.p34_host.documents import LarkDocuments, LarkHTTP
from adapters.p34_host.private import load_json, write_json


LIMIT = 5 * 1024 * 1024
UPLOAD_KEY = 'file_v3_00162_' + '11111111-1111-1111-1111-111111111111'
RETURNED_KEY = 'file_v3_00162_' + '22222222-2222-2222-2222-222222222222'
RESOURCE = '/im/v1/messages/message/resources/' + RETURNED_KEY + '?type=file'


class DocumentReadbackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = self.root / 'docs.env'
        self.env.write_text('P34_LARK_APP_ID=synthetic\nP34_LARK_APP_SECRET=synthetic\n')
        self.env.chmod(0o600)
        for p in (patch.object(socket.socket, 'connect', side_effect=AssertionError('TCP forbidden')),
                  patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS forbidden'))):
            p.start(); self.addCleanup(p.stop)

    def fixture(self, *, key=RETURNED_KEY, field=None, resource=b'fixture', auth_failure=False):
        calls = []
        item = {'message_id': 'message', 'chat_id': 'chat', 'msg_type': 'file',
                'body': {'content': json.dumps({'file_key': key})}}
        if field: item[field] = 'wrong'
        class Transport:
            def request(peer, method, path, **kwargs):
                calls.append((method, path, kwargs))
                if path == '/auth/v3/tenant_access_token/internal':
                    if auth_failure and len(calls) > 2:
                        raise TimeoutError('synthetic auth failure')
                    return {'code': 0, ('tenant_access_' + 'token'): 'dedicated-token'}
                if '/resources/' in path:
                    if isinstance(resource, Exception): raise resource
                    return resource
                if method == 'GET': return {'code': 0, 'data': {'items': [item]}}
                raise AssertionError('unexpected send/upload')
        docs = LarkDocuments(chat='chat', credential_file=self.env,
                             state_dir=self.root / 'state', transport=Transport())
        write_json(docs._path('delivery'), {'chat': 'chat', 'message_id': 'message',
                   'file_key': UPLOAD_KEY, 'sha': hashlib.sha256(b'fixture').hexdigest(), 'status': 'unknown'})
        return docs, calls

    def test_different_full_keys_same_bytes_confirm_by_sha(self):
        self.assertEqual(len(UPLOAD_KEY), 50); self.assertEqual(len(RETURNED_KEY), 50)
        self.assertEqual(UPLOAD_KEY[:14], RETURNED_KEY[:14])
        docs, calls = self.fixture()
        result = docs.readback('delivery', 'chat')
        self.assertEqual(result['status'], 'sent')
        self.assertEqual(result['evidence']['match'], 'content_sha256')
        self.assertEqual(result['evidence']['readback'], 'message_chat_file_content_sha256_matched')
        self.assertEqual(load_json(docs._path('delivery'))['status'], 'sent')
        resources = [c for c in calls if '/resources/' in c[1]]
        self.assertEqual(resources, [('GET', RESOURCE, {'token': 'dedicated-token'})])
        self.assertEqual(calls[2][2]['json_body'], {'app_id': 'synthetic', 'app_secret': 'synthetic'})
        self.assertEqual(docs.send_document(UPLOAD_KEY, 'chat', 'delivery')['status'], 'sent')
        self.assertEqual(len(calls), 4)

    def test_exact_key_confirms_without_download(self):
        docs, calls = self.fixture(key=UPLOAD_KEY)
        result = docs.readback('delivery', 'chat')
        self.assertEqual(result['status'], 'sent')
        self.assertEqual(result['evidence']['match'], 'file_key')
        self.assertEqual(result['evidence']['readback'], 'message_chat_file_matched')
        self.assertFalse(any('/resources/' in c[1] for c in calls))

    def test_resource_failures_stay_unknown_and_never_resend(self):
        for resource in (b'different', TimeoutError(), ValueError('limit'),
                         http.client.IncompleteRead(b'partial'), b'x' * (LIMIT + 1),
                         {'code': 0, 'data': {}}):
            with self.subTest(resource_type=type(resource).__name__):
                docs, calls = self.fixture(resource=resource)
                self.assertEqual(docs.readback('delivery', 'chat')['status'], 'unknown')
                self.assertEqual(load_json(docs._path('delivery'))['status'], 'unknown')
                restarted = LarkDocuments(chat='chat', credential_file=self.env,
                    state_dir=self.root / 'state', transport=docs.transport)
                self.assertEqual(restarted.send_document(UPLOAD_KEY, 'chat', 'delivery')['status'], 'unknown')
                self.assertEqual(len([c for c in calls if '/resources/' in c[1]]), 1)
                self.assertFalse(any(c[0] == 'POST' and c[1].startswith('/im/') for c in calls))

    def test_resource_auth_failure_stays_unknown(self):
        docs, calls = self.fixture(auth_failure=True)
        self.assertEqual(docs.readback('delivery', 'chat')['status'], 'unknown')
        self.assertFalse(any('/resources/' in c[1] for c in calls))

    def test_message_get_failure_stays_unknown_without_download_or_resend(self):
        docs, calls = self.fixture()
        with patch.object(docs, '_request', side_effect=TimeoutError()):
            self.assertEqual(docs.readback('delivery', 'chat')['status'], 'unknown')
        self.assertEqual(docs.send_document(UPLOAD_KEY, 'chat', 'delivery')['status'], 'unknown')
        self.assertEqual(calls, [])

    def test_wrong_message_chat_or_type_never_downloads(self):
        for field in ('message_id', 'chat_id', 'msg_type'):
            with self.subTest(field=field):
                docs, calls = self.fixture(field=field)
                self.assertEqual(docs.readback('delivery', 'chat')['status'], 'unknown')
                self.assertFalse(any('/resources/' in c[1] for c in calls))
                self.assertEqual(len(calls), 2)

    def test_returned_key_is_quoted_without_stripping(self):
        key = 'key ?#%'
        docs, calls = self.fixture(key=key)
        self.assertEqual(docs.readback('delivery', 'chat')['status'], 'sent')
        self.assertEqual(calls[-1][1], '/im/v1/messages/message/resources/' + quote(key, safe='') + '?type=file')


class MemorySocket:
    def __init__(self, data): self.data = data
    def makefile(self, mode): return io.BytesIO(self.data)


class DocumentResourceHTTPTests(unittest.TestCase):
    def request(self, headers, body=b'fixture', *, path=RESOURCE, method='GET', status=200, peer='8.8.8.8'):
        wire = ('HTTP/1.1 ' + str(status) + ' Test\r\n' + headers + '\r\n\r\n').encode() + body
        response = http.client.HTTPResponse(MemorySocket(wire)); response.begin()
        raw, secure, connection, context, timer = Mock(), Mock(), Mock(), Mock(), Mock()
        raw.getpeername.return_value = (peer, 443)
        context.wrap_socket.return_value = secure
        connection.getresponse.return_value = response
        self.connection, self.raw, self.context, self.timer = connection, raw, context, timer
        try:
            with patch('adapters.p34_host.documents._target', return_value=('8.8.8.8',)) as target, \
                 patch('adapters.p34_host.documents.socket.socket', return_value=raw), \
                 patch('adapters.p34_host.documents.ssl.create_default_context', return_value=context), \
                 patch('adapters.p34_host.documents.http.client.HTTPConnection', return_value=connection), \
                 patch('adapters.p34_host.documents.threading.Timer', return_value=timer) as timer_factory:
                self.target, self.timer_factory = target, timer_factory
                return LarkHTTP().request(method, path, token='dedicated-token')
        finally: response.close()

    def test_binary_limit_and_fixed_authenticated_tls_origin(self):
        body = b'\x00\xff' + b'x' * (LIMIT - 2)
        self.assertEqual(self.request('Content-Length: ' + str(LIMIT), body), body)
        self.raw.connect.assert_called_once_with(('8.8.8.8', 443))
        self.context.wrap_socket.assert_called_once_with(self.raw, server_hostname='open.larksuite.com')
        self.assertEqual(self.target.call_args.args[0], 'https://open.larksuite.com')
        self.assertEqual(self.connection.request.call_args.args[:2], ('GET', '/open-apis' + RESOURCE))
        self.assertEqual(self.connection.request.call_args.kwargs['headers'],
                         {'Connection': 'close', 'Accept-Encoding': 'identity',
                          ('Author' + 'ization'): 'Bearer dedicated-token', 'Content-Type': 'application/json; charset=utf-8'})
        self.assertGreater(self.timer_factory.call_args.args[0], 0)
        self.assertLessEqual(self.timer_factory.call_args.args[0], 30)
        self.timer.start.assert_called_once(); self.timer.cancel.assert_called_once()

    def test_only_exact_resource_endpoint_and_query_are_allowed(self):
        for path, method in ((RESOURCE.replace('type=file', 'type=image'), 'GET'),
                (RESOURCE + '&other=x', 'GET'), (RESOURCE + '#fragment', 'GET'),
                (RESOURCE.split('?')[0], 'GET'), (RESOURCE + '/extra', 'GET'),
                (RESOURCE.replace('/resources/', '/other/'), 'GET'),
                (RESOURCE.replace('/message/', '/message/extra/'), 'GET'),
                (RESOURCE.replace('/message/', '/../'), 'GET'),
                (RESOURCE.replace('/message/', '/message%2Fextra/'), 'GET'),
                (RESOURCE.replace(RETURNED_KEY, 'key%2Fextra'), 'GET'),
                (RESOURCE.replace(RETURNED_KEY, 'key%5Cextra'), 'GET'),
                ('https://example.invalid' + RESOURCE, 'GET'), (RESOURCE, 'POST'),
                ('/im/v1/messages/message/other', 'GET'),
                ('/im/v1/messages/message?type=file', 'GET')):
            with self.subTest(path=path, method=method), self.assertRaisesRegex(ValueError, 'lark_endpoint_rejected'):
                self.request('Content-Length: 7', path=path, method=method)
            self.target.assert_not_called(); self.connection.request.assert_not_called()

    def test_overflow_framing_truncation_encoding_and_redirect_fail_closed(self):
        cases = [('Content-Length: ' + str(LIMIT + 1), b'', 200),
                 ('Transfer-Encoding: chunked', (hex(LIMIT + 1)[2:] + '\r\n').encode() + b'x' * (LIMIT + 1) + b'\r\n0\r\n\r\n', 200),
                 ('Content-Length: 8', b'fixture', 200),
                 ('Transfer-Encoding: chunked', b'7\r\nfixture\r\n', 200),
                 ('Content-Length: 7\r\nTransfer-Encoding: chunked', b'fixture', 200),
                 ('Content-Length: 7\r\ncontent-length: 7', b'fixture', 200),
                 ('Content-Length: -7', b'fixture', 200),
                 ('Content-Length: 7\r\nContent-Encoding: gzip', b'fixture', 200),
                 ('Content-Length: 7\r\nLocation: https://example.invalid', b'fixture', 302),
                 ('Content-Length: 7', b'fixture', 403),
                 ('Content-Length: 7', b'fixture', 500),
                 ('Content-Type: application/octet-stream', b'fixture', 200)]
        for headers, body, status in cases:
            with self.subTest(headers=headers), self.assertRaises((ValueError, http.client.HTTPException)):
                self.request(headers, body, status=status)
            self.assertEqual(self.connection.request.call_count, 1)

    def test_json_limit_remains_one_million(self):
        with self.assertRaisesRegex(ValueError, 'lark_response_limit'):
            self.request('Content-Length: 1000001', path='/im/v1/messages/message')

    def test_chunked_resource_returns_raw_bytes(self):
        self.assertEqual(self.request('Transfer-Encoding: chunked', b'3\r\n\x00\xffx\r\n0\r\n\r\n'), b'\x00\xffx')

    def test_resource_peer_mismatch_blocks_request(self):
        with self.assertRaisesRegex(ValueError, 'lark_peer_mismatch'):
            self.request('Content-Length: 7', peer='1.1.1.1')
        self.connection.request.assert_not_called()
