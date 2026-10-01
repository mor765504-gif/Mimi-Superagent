import unittest
import json
import tempfile
from pathlib import Path

from assisthub_core.store import Store
from assisthub_core.research.service import ResearchService
from adapters.public_research.contracts import ExecutionResult
from adapters.public_research.intelligence import public_tools
from adapters.public_research.mcp_server import TOOLS
from adapters.public_research.service import PublicResearchService
from adapters.public_research.web import WebAdapter


class WireContractTests(unittest.IsolatedAsyncioTestCase):
    def test_obsolete_profile_fragments_are_absent(self):
        root = Path(__file__).resolve().parents[3] / 'deploy/hermes/p34wire'
        self.assertFalse((root / 'secretary-p3.fragment.yaml').exists())
        self.assertFalse((root / 'frugal-p34.fragment.yaml').exists())

    async def test_missing_generic_search_is_an_explicit_unavailable_result(self):
        class Execution:
            async def execute(self, request):
                return ExecutionResult(request.execution_id, 'unavailable', {}, (),
                                      ('web_search_unavailable',),
                                      ('web_search_unavailable',), ())

        result = await WebAdapter(Execution()).research('fixture-id', {'question': 'latest release'})
        self.assertEqual('unknown', result['status'])
        self.assertEqual('unavailable', result['availability'])
        self.assertEqual('web_search_unavailable', result['reason'])
        self.assertIn('web_search_unavailable', result['coverage']['gaps'])

    async def test_missing_web_transport_is_persisted_and_read_back_by_core(self):
        with tempfile.TemporaryDirectory() as root:
            store = Store(Path(root) / 'core.db', Path(root) / 'blobs')
            self.addCleanup(store.close)
            core = ResearchService(store, 'fixture-owner', 'secretary')
            service = PublicResearchService(core, WebAdapter(None), None)
            result = await service.run('research_public', {'question': 'latest release'}, 'trusted-event')
            self.assertEqual('unknown', result['status'])
            self.assertEqual('unavailable', result['availability'])
            self.assertEqual('web_search_unavailable', result['reason'])
            self.assertEqual([], result['usage_refs'])
            self.assertEqual(result, service.get_research_result(result['execution_id']))
            self.assertEqual(result, await service.run('research_public', {'question': 'latest release'}, 'trusted-event'))

    def test_registered_local_tools_are_github_and_known_url_only(self):
        class Github:
            def search_repositories(self, *args, **kwargs):
                return {'status': 'ok', 'repositories': [], 'sources': [], 'coverage_gaps': []}

        class PublicText:
            async def fetch_public_text(self, *args, **kwargs):
                return {'status': 'unknown', 'coverage_gaps': ['fixture']}

        registry = public_tools(github=Github(), public_text=PublicText())([], [], [])
        self.assertEqual({'search_repositories', 'fetch_public_text'}, set(registry._tools))
        self.assertNotIn('web_search', registry._tools)
        self.assertEqual({'research_public', 'inspect_github', 'get_research_result'},
                         {tool['name'] for tool in TOOLS})

    async def test_known_url_success_keeps_status_and_reports_web_search_capability(self):
        from adapters.public_research.contracts import FakeExecutionPort
        from adapters.public_research.tests.test_research import answer
        result = await WebAdapter(FakeExecutionPort(answer)).research('fixture', {'question': 'known URL'})
        self.assertEqual('ok', result['status'])
        self.assertEqual({'availability': 'unavailable', 'reason': 'web_search_unavailable'},
                         result['capabilities']['web_search'])

    def test_profile_fragments_use_the_narrow_tool_allowlists(self):
        root = Path(__file__).resolve().parents[3]
        for profile, filename, server_names in (
            ('default', 'default-p34.fragment.yaml', {'public-research', 'ebook-acquire'}),
        ):
            config = json.loads((root / 'deploy/hermes/p34wire' / filename).read_text())
            self.assertEqual(server_names, set(config['mcp_servers']))
            mcp_toolsets = {'mcp-' + name for name in server_names}
            # feishu additionally reads approved native skills (closeout fix 8600c41); nothing else.
            self.assertEqual({'feishu': mcp_toolsets | {'assisthub-skills-read'}, 'cli': mcp_toolsets},
                             {platform: set(toolsets) for platform, toolsets in config['platform_toolsets'].items()})
            for name, server in config['mcp_servers'].items():
                expected = ({'research_public', 'inspect_github', 'get_research_result'} if name == 'public-research'
                            else {'find_ebooks', 'get_ebook_request', 'acquire_ebook', 'deliver_ebook'})
                self.assertEqual(expected, set(server['tools']['include']))
                self.assertEqual({'include'}, set(server['tools']))
                self.assertEqual(['-m', 'adapters.p34_host.launcher'], server['args'][:2])
                self.assertEqual(profile, server['args'][server['args'].index('--scope') + 1])
                self.assertEqual('assisthub_p34_host:' + ('default_research' if name == 'public-research' else 'default_ebooks'), server['args'][server['args'].index('--bootstrap') + 1])
                self.assertEqual({'PYTHONPATH', 'PYTHONDONTWRITEBYTECODE'}, set(server['env']))


if __name__ == '__main__':
    unittest.main()
