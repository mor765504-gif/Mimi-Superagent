"""Optional P3 host bridge: one read tool and one local_calls charge per search."""
import copy

from adapters.intelligence.policy import ReadTool


def search_tool(transport, collected, gaps, domains=()):
    """Use execution-local evidence/gaps, and host-selected domains only.

    P3 can append this tool to its existing GitHub/fetch registry. The runner
    owns permissions, argument validation, cancellation and local_calls budget.
    """
    async def search(args, context):
        result = await transport.search(args['query'], allowed_domains=domains, max_results=5)
        for src in result['sources']:
            if not any(old['source_id'] == src['source_id'] for old in collected):
                collected.append(copy.deepcopy(src))
        gaps.extend(result['coverage_gaps'])
        return result
    return ReadTool('search_web', 'Search public web links and snippets; target pages are unverified.',
                    {'type': 'object', 'properties': {'query': {'type': 'string'}},
                     'required': ['query'], 'additionalProperties': False}, search)
