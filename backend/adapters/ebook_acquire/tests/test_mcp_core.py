import json
import unittest
from adapters.resources.tests.core_socket import start_core
from adapters.resources.tests.test_resources import FakeTransport, FakeResponse, epub_fixture, PUBLIC_IP
from adapters.ebook_acquire.sources.base import Page
from adapters.ebook_acquire.mcp_server import EbookMCPServer


class EbookSocketTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root, self.server = start_core(self)
        self.content = epub_fixture()
        self.downloads = self.root/'download'
        self.downloads.mkdir(mode=0o700)
        test = self
        class Source:
            source_id = 'fixture'
            calls = 0
            def search(self, *args):
                self.calls += 1
                return Page([{'candidate_id': 'selected', 'source_id': 'fixture',
                    'source_record_id': 'fixture:epub', 'title': '合成测试书', 'authors': ['测试作者'],
                    'format': 'epub', 'filename': 'selected.epub', 'access_kind': 'direct_download',
                    'download_url': 'https://example.org/selected.epub', 'source_refs': ['fixture:metadata']}])
        class Documents:
            sends = 0
            timeout = False
            def upload_document(self, content, media, did):
                test.assertEqual(test.content, content)
                test.assertFalse(test.server.store.conn.in_transaction)
                return 'uploaded'
            def send_document(self, file, chat, did):
                self.sends += 1
                test.assertEqual('hidden-chat', chat)
                if self.timeout:
                    raise TimeoutError('private transport detail')
                return {'status': 'sent', 'message_id': 'message', 'evidence': {
                    'delivery_id': did, 'chat_id': chat, 'message_id': 'message', 'evidence_ref': 'fixture:send'}}
        self.source, self.documents = Source(), Documents()
        self.transport = FakeTransport(FakeResponse(self.content, headers={
            'Content-Type': 'application/epub+zip', 'Content-Length': str(len(self.content))}))
        self.mcp = EbookMCPServer.from_core(self.root/'worker.sock', sources=[self.source],
            transport=self.transport, resolver=lambda *a, **kw: [PUBLIC_IP],
            temp_dir=self.downloads, documents=self.documents)

    async def call(self, name, args, key='trusted-event'):
        return await self.mcp.handle({'id': 1, 'method': 'tools/call',
            'params': {'name': name, 'arguments': args}}, request_key=key)

    def data(self, reply):
        self.assertNotIn('error', reply)
        return json.loads(reply['result']['content'][0]['text'])

    async def find(self):
        return self.data(await self.call('find_ebooks', {'query': {'title': '合成测试书'}}, 'find'))

    async def acquire(self):
        found = await self.find()
        return self.data(await self.call('acquire_ebook', {'request_id': found['request_id'],
            'candidate_id': 'selected', 'expected_candidate_version': found['version']}, 'acquire'))

    async def test_find_ebooks(self):
        found = await self.find()
        self.assertEqual('ok', found['status'])
        self.assertEqual(found, await self.find())
        self.assertEqual(1, self.source.calls)
        for secret in ('hidden-owner', 'hidden-chat', 'download_url', 'request_key'):
            self.assertNotIn(secret, json.dumps(found))

    async def test_get_ebook_request(self):
        found = await self.find()
        read = self.data(await self.call('get_ebook_request', {'request_id': found['request_id'], 'view': 'history'}, None))
        self.assertEqual(found['request_id'], read['request_id'])
        self.assertIn('history', read)
        self.assertEqual(1, self.source.calls)

    async def test_acquire_ebook(self):
        artifact = await self.acquire()
        self.assertEqual('valid', artifact['verification']['format_integrity'])
        self.assertEqual('matched', artifact['verification']['identity_status'])
        self.assertEqual(artifact, await self.acquire())
        self.assertEqual(1, len(self.transport.calls))
        self.assertEqual([], list(self.downloads.iterdir()))
        self.assertEqual(self.content, self.mcp.service.core.artifact_content(artifact['artifact_id']))

    async def test_deliver_ebook(self):
        artifact = await self.acquire()
        args = {'artifact_id': artifact['artifact_id'], 'target': 'current_chat'}
        sent = self.data(await self.call('deliver_ebook', args, 'send'))
        self.assertEqual('sent', sent['status'])
        self.assertEqual('sent', self.data(await self.call('deliver_ebook', args, 'new-key'))['status'])
        self.assertEqual(1, self.documents.sends)

    async def test_uncertain_delivery_is_not_resent(self):
        artifact = await self.acquire()
        self.documents.timeout = True
        args = {'artifact_id': artifact['artifact_id']}
        self.assertEqual('unknown', self.data(await self.call('deliver_ebook', args, 'send'))['status'])
        self.assertEqual('unknown', self.data(await self.call('deliver_ebook', args, 'new-key'))['status'])
        self.assertEqual(1, self.documents.sends)

    async def test_inline_limit_prevents_adoption(self):
        self.transport.responses[0].headers['Content-Length'] = str(5*1024*1024+1)
        self.assertEqual({'status': 'needs_user', 'reason': 'resource_limit'}, await self.acquire())
        self.assertEqual([], list(self.downloads.iterdir()))
        self.assertEqual(0, self.server.store.conn.execute('SELECT count(*) FROM resource_artifacts').fetchone()[0])

    async def test_forged_context_missing_ingress_and_scope(self):
        for field in ('request_key', 'owner', 'profile', 'scope', 'target_chat'):
            self.assertIn('error', await self.call('find_ebooks', {'query': {'title': 'q'}, field: 'forged'}))
        self.assertIn('error', await self.call('find_ebooks', {'query': {'title': 'q'}}, None))
        self.assertIn('error', await self.call('register_artifact', {}))
        found = await self.find()
        self.mcp = EbookMCPServer.from_core(self.root/'worker.sock', sources=[], scope='other')
        denied = await self.call('get_ebook_request', {'request_id': found['request_id']}, None)
        self.assertEqual('SERVICE_REJECTED', denied['error']['data']['code'])
