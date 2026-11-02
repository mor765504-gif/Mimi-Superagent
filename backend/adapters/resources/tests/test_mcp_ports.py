"""Port/framing checks complement, and never replace, real socket acceptance."""
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from assisthub_core.core_protocol import CoreError, CoreUnavailable, encode
from assisthub_core.server import _RequestHandler
from assisthub_core.service_host import CoreServiceHost
from assisthub_core.store import Store
from adapters.public_research.mcp_server import ResearchMCPServer
from adapters.public_research.web import WebAdapter
from adapters.public_research.github import GitHubAdapter
from adapters.public_research.contracts import FakeExecutionPort
from adapters.public_research.tests.test_research import FakeHTTP, answer, repo
from adapters.ebook_acquire.core_port import CoreResourcePort, MAX_INLINE_BYTES
from adapters.ebook_acquire.mcp_server import EbookMCPServer
from adapters.ebook_acquire.sources.base import Page
from adapters.resources.mcp_stdio import serve
from adapters.resources.tests.test_resources import epub_fixture, FakeTransport, FakeResponse, PUBLIC_IP


class PortTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = Store(self.root/'core.db', self.root/'blobs')
        self.addCleanup(self.store.close)
        services = CoreServiceHost(self.store, scopes={
            'secretary': {'owner': 'owner', 'profile': 'secretary'},
            'frugal': {'owner': 'owner', 'profile': 'frugal', 'chat': 'chat'},
        })
        self.operations = []
        def framed(client, op, args=None):
            self.operations.append((op, args))
            handler = object.__new__(_RequestHandler)
            handler.server = SimpleNamespace(store=self.store, privileged=False,
                owner_server=SimpleNamespace(services=services))
            replies = []
            handler._respond = replies.append
            handler._dispatch(encode({'v': '1', 'id': 'fixture', 'op': op, 'args': args or {}}))
            response = json.loads(json.dumps(replies[0]))
            if not response['ok']:
                raise CoreError(response['error']['code'], response['error']['message'])
            return response['result']
        guard = patch('assisthub_core.core_protocol.CoreClient.call', framed)
        guard.start()
        self.addCleanup(guard.stop)

    async def invoke(self, mcp, name, args, key='event'):
        reply = await mcp.handle({'id': 1, 'method': 'tools/call',
            'params': {'name': name, 'arguments': args}}, request_key=key)
        self.assertNotIn('error', reply)
        return json.loads(reply['result']['content'][0]['text'])

    async def test_research_wire_arguments_and_saved_read(self):
        executor = FakeExecutionPort(answer)
        http = FakeHTTP(repo())
        mcp = ResearchMCPServer.from_core('unused', web=WebAdapter(executor),
            github=GitHubAdapter(http, environ={}))
        result = await self.invoke(mcp, 'research_public', {'question': 'release'})
        self.assertEqual('ok', result['status'])
        self.assertEqual(result, await self.invoke(mcp, 'get_research_result', {'execution_id': result['execution_id']}))
        self.assertEqual(result, await self.invoke(mcp, 'research_public', {'question': 'release'}))
        self.assertEqual(1, len(executor.requests))
        self.assertEqual('ok', (await self.invoke(mcp, 'inspect_github', {'repo': 'org/project'}, 'github'))['status'])
        self.assertTrue(all(domain == 'research' and args['scope'] == 'secretary' for domain, args in self.operations))

    async def test_ebook_wire_adoption_and_delivery(self):
        content = epub_fixture()
        class Source:
            source_id = 'fixture'
            def search(self, *args):
                return Page([{'candidate_id': 'selected', 'title': '合成测试书', 'authors': ['测试作者'],
                    'format': 'epub', 'access_kind': 'direct_download', 'source_refs': ['fixture:metadata'],
                    'filename': 'selected.epub', 'download_url': 'https://example.org/selected.epub'}])
        test = self
        class Documents:
            sends = 0
            def upload_document(self, body, media, did):
                test.assertEqual(content, body)
                return 'uploaded'
            def send_document(self, fid, chat, did):
                self.sends += 1
                return {'status': 'sent', 'message_id': 'msg', 'evidence': {
                    'delivery_id': did, 'chat_id': chat, 'message_id': 'msg', 'evidence_ref': 'fixture:send'}}
        docs = Documents()
        transport = FakeTransport(FakeResponse(content, headers={'Content-Type': 'application/epub+zip'}))
        mcp = EbookMCPServer.from_core('unused', sources=[Source()], transport=transport,
            resolver=lambda *a, **kw: [PUBLIC_IP], temp_dir=self.root, documents=docs)
        found = await self.invoke(mcp, 'find_ebooks', {'query': {'title': '合成测试书'}})
        self.assertEqual('ok', found['status'])
        read = await self.invoke(mcp, 'get_ebook_request', {'request_id': found['request_id'], 'view': 'history'})
        self.assertIn('history', read)
        artifact = await self.invoke(mcp, 'acquire_ebook', {'request_id': found['request_id'],
            'candidate_id': 'selected', 'expected_candidate_version': found['version']}, 'acquire')
        self.assertEqual('valid', artifact['verification']['format_integrity'])
        args = {'artifact_id': artifact['artifact_id']}
        self.assertEqual('sent', (await self.invoke(mcp, 'deliver_ebook', args, 'send'))['status'])
        self.assertEqual('sent', (await self.invoke(mcp, 'deliver_ebook', args, 'new-key'))['status'])
        self.assertEqual(1, docs.sends)
        adoption = next(args['args'] for domain, args in self.operations if args['operation'] == 'adopt_artifact')
        self.assertNotIn('content', adoption)
        self.assertEqual(content, base64.b64decode(adoption['content_b64'], validate=True))
        self.assertTrue(all(domain == 'resources' for domain, args in self.operations))

    async def test_stdio_ingress_is_out_of_band_and_missing_is_closed(self):
        executor = FakeExecutionPort(answer)
        mcp = ResearchMCPServer.from_core('unused', web=WebAdapter(executor), github=None)
        message = {'id': 'not-a-request-key', 'method': 'tools/call', 'request_key': 'forged',
                   'params': {'name': 'research_public', 'arguments': {'question': 'q'}}}
        output = io.StringIO()
        await serve(mcp, input_stream=io.StringIO(json.dumps(message)+'\n'), output_stream=output)
        self.assertIn('error', json.loads(output.getvalue()))
        self.assertEqual([], executor.requests)
        output = io.StringIO()
        await serve(mcp, input_stream=io.StringIO(json.dumps(message)+'\n'), output_stream=output,
                    trusted_ingress=lambda: 'authenticated-event')
        self.assertIn('result', json.loads(output.getvalue()))
        self.assertEqual('authenticated-event', self.operations[0][1]['args']['request_key'])

    async def test_core_errors_sanitized_without_retry(self):
        for error in (CoreError('SERVICE_UNAVAILABLE', 'private scope detail'), CoreUnavailable('private socket')):
            mcp = ResearchMCPServer.from_core('unused', web=None, github=None)
            with patch.object(mcp.service.persistence.client, 'research', side_effect=error) as rpc:
                reply = await mcp.handle({'id': 1, 'method': 'tools/call', 'params': {
                    'name': 'research_public', 'arguments': {'question': 'q'}}}, request_key='event')
                self.assertEqual(-32000, reply['error']['code'])
                self.assertNotIn('private', json.dumps(reply))
                self.assertEqual(1, rpc.call_count)

    def test_inline_adoption_limit_and_chunk_progress(self):
        port = CoreResourcePort('unused')
        with self.assertRaisesRegex(ValueError, 'inline_resource_limit'):
            port.call('adopt_artifact', {'content': b'x'*(MAX_INLINE_BYTES+1)})
        self.assertEqual([], self.operations)
        parts = [dict(content_b64=base64.b64encode(b'ab').decode(), offset=0, total_bytes=3, eof=False),
                 dict(content_b64=base64.b64encode(b'c').decode(), offset=2, total_bytes=3, eof=True)]
        with patch.object(port, 'call', side_effect=parts) as rpc:
            self.assertEqual(b'abc', port.artifact_content('artifact'))
            self.assertEqual(2, rpc.call_args_list[1].args[1]['offset'])
        with patch.object(port, 'call', return_value=dict(content_b64='', offset=0, total_bytes=3, eof=False)):
            with self.assertRaisesRegex(ValueError, 'invalid_artifact_chunk'):
                port.artifact_content('artifact')
