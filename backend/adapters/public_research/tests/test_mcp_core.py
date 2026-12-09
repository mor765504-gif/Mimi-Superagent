import json
import unittest
from assisthub_core import contracts
from adapters.resources.tests.core_socket import start_core
from adapters.public_research.contracts import FakeExecutionPort
from adapters.public_research.github import GitHubAdapter
from adapters.public_research.web import WebAdapter
from adapters.public_research.mcp_server import ResearchMCPServer
from adapters.public_research.tests.test_research import FakeHTTP, answer, repo


class ResearchSocketTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root, self.server = start_core(self)
        self.executor = FakeExecutionPort(answer)
        self.http = FakeHTTP(repo())
        self.mcp = ResearchMCPServer.from_core(self.root/'worker.sock',
            web=WebAdapter(self.executor), github=GitHubAdapter(self.http, environ={}))
        self.assertEqual(contracts.SCHEMA_VERSION, self.mcp.service.persistence.client.ping()['schema_version'])

    async def call(self, name, arguments, key='trusted-event'):
        return await self.mcp.handle({'id': 1, 'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments}}, request_key=key)

    def data(self, reply):
        self.assertNotIn('error', reply)
        return json.loads(reply['result']['content'][0]['text'])

    async def test_research_public(self):
        result = self.data(await self.call('research_public', {'question': 'release'}))
        self.assertEqual('ok', result['status'])
        self.assertEqual(result, self.data(await self.call('research_public', {'question': 'release'})))
        self.assertEqual(1, len(self.executor.requests))
        self.assertEqual(['usage-attempt'], result['usage_refs'])

    async def test_inspect_github(self):
        result = self.data(await self.call('inspect_github', {'repo': 'org/project'}))
        self.assertEqual('ok', result['status'])
        self.assertEqual(1, len(self.http.calls))
        self.assertEqual([], self.executor.requests)

    async def test_get_research_result(self):
        result = self.data(await self.call('research_public', {'question': 'release'}))
        self.assertEqual(result, self.data(await self.call('get_research_result',
            {'execution_id': result['execution_id']}, None)))
        self.assertEqual(1, len(self.executor.requests))

    async def test_ingress_scope_and_host_ops_fail_closed(self):
        for extra in ('owner', 'profile', 'request_key', 'scope'):
            self.assertIn('error', await self.call('research_public', {'question': 'q', extra: 'forged'}))
        self.assertIn('error', await self.call('research_public', {'question': 'q'}, None))
        self.assertIn('error', await self.call('trusted_enrollment', {}))
        result = self.data(await self.call('research_public', {'question': 'release'}))
        self.mcp = ResearchMCPServer.from_core(self.root/'worker.sock', web=None, github=None, scope='other')
        denied = await self.call('get_research_result', {'execution_id': result['execution_id']})
        self.assertEqual('SERVICE_REJECTED', denied['error']['data']['code'])
        self.assertNotIn('hidden-owner', json.dumps(denied))

    async def test_cancel_preserves_usage_without_result(self):
        def cancel(request):
            self.mcp.service.persistence.cancel_research_request(request.execution_id)
            return answer(request)
        self.executor.respond = cancel
        result = self.data(await self.call('research_public', {'question': 'release'}))
        self.assertEqual('unknown', result['status'])
        self.assertEqual(['cancelled'], result['coverage']['gaps'])
        self.assertEqual(0, self.server.store.conn.execute('SELECT count(*) FROM research_results').fetchone()[0])
        self.assertEqual(1, self.server.store.conn.execute('SELECT count(*) FROM research_attempt_usage').fetchone()[0])

    async def test_socket_pending_recovery_claims_original_generation_once(self):
        from adapters.public_research.web import public_arguments
        port = self.mcp.service.persistence
        eid = port.create_research_request(
            'research_public', 'trusted-event', public_arguments({'question': 'release'}))['execution_id']
        result = self.data(await self.call('research_public', {'question': 'release'}))
        self.assertEqual(eid, result['execution_id'])
        self.assertEqual('ok', result['status'])
        self.assertEqual(result, self.data(await self.call('research_public', {'question': 'release'})))
        self.assertEqual(1, len(self.executor.requests))
        row = self.server.store.conn.execute(
            'SELECT generation FROM research_requests WHERE execution_id=?', (eid,)).fetchone()
        self.assertEqual(1, row[0])

    async def test_socket_running_recovery_stale_cas_preserves_unknown_usage(self):
        from adapters.public_research.web import public_arguments
        port = self.mcp.service.persistence
        eid = port.create_research_request(
            'research_public', 'trusted-event', public_arguments({'question': 'release'}))['execution_id']
        attempt = port.begin_attempt(eid)
        port.record_usage_refs(eid, usage_refs=['original-usage'], **attempt)
        result = self.data(await self.call('research_public', {'question': 'release'}))
        self.assertEqual(eid, result['execution_id'])
        self.assertEqual('unknown', result['status'])
        self.assertEqual(['running'], result['unknowns'])
        self.assertEqual([], self.executor.requests)
        self.assertTrue(port.attempt_active(eid, **attempt))
        refs = self.server.store.conn.execute(
            'SELECT usage_refs_json FROM research_attempt_usage WHERE execution_id=?', (eid,)).fetchone()[0]
        self.assertEqual(['original-usage'], json.loads(refs))
