"""Read-only P3 transport bridge. No default web transport or provider plugin.

Available search is the existing public GitHub search transport; general web
search remains unconfigured. Public text fetch uses the existing DNS/redirect-
checking PublicTextPort supplied by the host. Evidence is collected per execution.
"""
import copy

from adapters.intelligence.policy import ReadTool, ReadToolRegistry
from .evidence import public_url
from .web import WebAdapter


def public_tools(*, github=None, public_text=None):
    def build(collected, gaps, domains):
        def remember(result):
            for raw in result.get('sources', []) + ([result['source']] if 'source' in result else []):
                if isinstance(raw, dict) and public_url(raw.get('url'), domains):
                    if not any(s['source_id'] == raw['source_id'] for s in collected):
                        collected.append(copy.deepcopy(raw))
            gaps.extend(result.get('coverage_gaps', []))
            return result
        tools = []
        if github is not None:
            def search(args, context):
                # Never call owned/private endpoints or read host credentials.
                return remember(github.search_repositories(args['query'], scope='public'))
            tools.append(ReadTool('search_repositories', 'Search public GitHub repositories only.',
                {'type': 'object', 'properties': {'query': {'type': 'string'}},
                 'required': ['query'], 'additionalProperties': False}, search))
        if public_text is not None:
            async def fetch(args, context):
                if not public_url(args['url'], domains):
                    raise ValueError('public_domain_policy')
                result = await WebAdapter(None, public_text).fetch_public_text(args['url'])
                if result.get('source') and not public_url(result['source']['url'], domains):
                    raise ValueError('redirect_domain_policy')
                return remember(result)
            tools.append(ReadTool('fetch_public_text', 'Fetch bounded text at a public URL.',
                {'type': 'object', 'properties': {'url': {'type': 'string'}},
                 'required': ['url'], 'additionalProperties': False}, fetch))
        return ReadToolRegistry(tools)
    return build


def make_execution_port(*, github=None, public_text=None, **kwargs):
    from adapters.intelligence.ports import make_port
    return make_port('public_research', public_tools=public_tools(github=github, public_text=public_text), **kwargs)
