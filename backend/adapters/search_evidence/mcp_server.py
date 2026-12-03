"""Host-bound search/evidence tools; no ambient credentials or network fallback."""
import asyncio
import os
from adapters.capability_contracts import CapabilityResult, MaterialRef
from adapters.grounding.mcp_server import (
    _reply, bound, env_context, project, serve, tool, unavailable, validate_arguments)
from . import service, extract, evidence
from .providers.ddg_html import DDGHTMLProvider
from .providers.openalex import OpenAlexProvider
from .providers.crossref import CrossrefProvider
from .providers.native_http import NativeHTTP
from .occurrence import (
    CONTINUATION_FIELDS,
    OPTIONAL_CONTINUATION_FIELDS,
    valid_visited_cursor_digests,
)
from .providers.direct_stub import DirectStubProvider


def default_providers(host_ctx):
    providers = [DDGHTMLProvider(host_ctx.get('ddg_http')),
                 OpenAlexProvider(host_ctx['openalex_http'] if 'openalex_http' in host_ctx
                                  else NativeHTTP('openalex')),
                 CrossrefProvider(host_ctx['crossref_http'] if 'crossref_http' in host_ctx
                                  else NativeHTTP('crossref'))]
    providers.extend(DirectStubProvider(name) for name in host_ctx.get('direct_provider_names', ()))
    return tuple(providers)


def default_image_providers(host_ctx):
    from .host_web import default_image_providers as _default_image_providers
    return _default_image_providers(host_ctx)


def media_tools_list():
    """Additive VNext16 image discovery and scoped media ref resolution tools."""
    return [
        tool(
            'image_search',
            'Discover and rank candidate public images with provenance; discovery does not visually verify image bytes.',
            {
                'query': {'type': 'string'},
                'mode': {'type': 'string', 'enum': ['lookup', 'coverage']},
                'limit': {'type': 'number', 'minimum': 1, 'maximum': 50},
                'freshness': {'type': ['string', 'object', 'null']},
            },
            ['query'],
        ),
        tool(
            'resolve_media_ref',
            'Resolve a host-issued scoped ref (src:/img:/evd:<12hex>) within the active session scope.',
            {
                'ref': {'type': 'string'},
                'include_occurrences': {'type': 'boolean'},
            },
            ['ref'],
        ),
    ]


def all_tools_list():
    """All search-evidence tools including additive VNext16 media-evidence tools."""
    return tools_list(include_media=True)


def tools_list(*, include_media=None):
    base = [tool('search_sources', 'Discover candidate public sources with a requested freshness; discovery does not read their bodies.',
                 {'query': {'type': 'string'}, 'freshness': {'type': ['string', 'object', 'null']},
                  'mode': {'type': 'string', 'enum': ['lookup', 'coverage']},
                  'continuation': {'type': ['object', 'null'], 'additionalProperties': False,
                                   'required': sorted(CONTINUATION_FIELDS),
                                   'properties': {
                                       'query_digest': {'type': 'string'},
                                       'mode': {'type': 'string', 'enum': ['lookup', 'coverage']},
                                       'provider_index': {'type': 'integer', 'minimum': 0},
                                       'provider': {'type': 'string'},
                                       'cursor': {'type': ['string', 'null']},
                                       'visited_cursor_digests': {'type': 'array', 'items': {'type': 'string'}}}}}, ['query']),
            tool('read_source', 'Read an authorized source into located evidence, preserving its snapshot and coverage gaps.',
                 {'ref': {'type': ['string', 'object']},
                  'objective': {'type': ['string', 'null']},
                  'continuation': {'type': ['object', 'null'], 'additionalProperties': False,
                                   'required': ['block_index', 'material_ref'],
                                   'properties': {
                                       'block_index': {'type': 'integer', 'minimum': 0},
                                       'material_ref': {'type': 'object'}}}}, ['ref']),
            tool('build_evidence', 'Build an evidence pack from explicitly selected host-held candidate references.',
                 {'task_ref': {'type': 'string', 'description': 'Must match the current authenticated task.'},
                  'candidate_refs': {'type': 'array', 'items': {'type': 'string'}}}, ['candidate_refs'])]
    if include_media is None:
        include_media = os.environ.get('ASSISTHUB_SEARCH_MEDIA_TOOLS', '').strip().lower() in ('1', 'true', 'yes')
    if include_media:
        return base + media_tools_list()
    return base


def call_tool(name, arguments, *, host_ctx=None):
    specs = {t['name']: t for t in all_tools_list()}
    if name not in specs:
        raise ValueError('unknown_tool')
    ctx = env_context() if host_ctx is None else dict(host_ctx)
    # Shared grounding rejects arbitrary provider routing. This exact resume
    # selector is response provenance only; service validates it before any call.
    continuation = None
    validation_args = arguments
    if name == 'search_sources' and isinstance(arguments, dict) and 'continuation' in arguments:
        continuation = arguments['continuation']
        if continuation is not None:
            if not isinstance(continuation, dict):
                raise ValueError('invalid_continuation')
            keys = set(continuation)
            if not (CONTINUATION_FIELDS <= keys <= (CONTINUATION_FIELDS | OPTIONAL_CONTINUATION_FIELDS)):
                raise ValueError('invalid_continuation')
            if (not isinstance(continuation['provider'], str)
                    or not isinstance(continuation['query_digest'], str)
                    or continuation['mode'] not in ('lookup', 'coverage')
                    or type(continuation['provider_index']) is not int
                    or (continuation['cursor'] is not None and not isinstance(continuation['cursor'], str))):
                raise ValueError('invalid_continuation')
            if ('visited_cursor_digests' in continuation
                    and not valid_visited_cursor_digests(continuation['visited_cursor_digests'])):
                raise ValueError('invalid_continuation')
        validation_args = {k: v for k, v in arguments.items() if k != 'continuation'}
    args = validate_arguments(validation_args, specs[name]['inputSchema'], ctx)
    if name == 'read_source' and args.get('continuation') is not None:
        read_cont = args['continuation']
        if (not isinstance(read_cont, dict) or set(read_cont) != {'block_index', 'material_ref'}
                or type(read_cont['block_index']) is not int or read_cont['block_index'] < 0
                or not isinstance(read_cont['material_ref'], dict)):
            raise ValueError('invalid_continuation')
    if name == 'image_search' and 'limit' in args:
        limit = args['limit']
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError('invalid_image_limit')
    if not bound(ctx):
        return project(unavailable())
    try:
        if name == 'search_sources':
            if not ctx.get('providers'):
                ctx['providers'] = default_providers(ctx)
            if not ctx.get('scope') or not ctx.get('budget'):
                return project(unavailable('search_host_policy_unconfigured'))
            result = asyncio.run(service.search(args['query'], None, args.get('freshness'), None, host_ctx=ctx, mode=args.get('mode', 'lookup'),
                                                continuation=continuation))
        elif name == 'read_source':
            if ctx.get('fetch_port') is None or not ctx.get('budget'):
                return project(unavailable('source_fetch_unconfigured'))
            ref = args['ref']
            if isinstance(ref, dict) and 'blob_ref' in ref:
                ref = MaterialRef.from_dict(ref)
            result = asyncio.run(extract.read(ref, args.get('objective'), None,
                                             host_ctx=ctx, fetch_port=ctx['fetch_port'],
                                             continuation=args.get('continuation')))
        elif name == 'build_evidence':
            if not callable(ctx.get('resolve_candidate')) or not ctx.get('evidence_policy'):
                return project(unavailable('evidence_resolver_unconfigured'))
            candidates = [ctx['resolve_candidate'](ref) for ref in args['candidate_refs']]
            pack = evidence.build_evidence_pack(ctx['task_ref'], candidates, ctx['evidence_policy'], host_ctx=ctx)
            result = CapabilityResult('ok' if pack.coverage['status'] == 'complete' else 'partial',
                                      pack.to_dict(), tuple(i.evidence_id for i in pack.items),
                                      tuple(pack.missing_items), (), None)
        elif name == 'image_search':
            if not ctx.get('scope') or not ctx.get('budget'):
                return project(unavailable('image_search_host_policy_unconfigured'))
            from .host_web import run_image_search
            result = asyncio.run(run_image_search(
                args['query'],
                host_ctx=ctx,
                mode=args.get('mode', 'coverage'),
                limit=args.get('limit', 10),
                freshness=args.get('freshness'),
            ))
        elif name == 'resolve_media_ref':
            from .host_web import resolve_media_ref
            result = resolve_media_ref(
                args['ref'],
                host_ctx=ctx,
                include_occurrences=args.get('include_occurrences', True),
            )
        else:
            raise ValueError('unknown_tool')
    except PermissionError:
        result = CapabilityResult('needs_authorization', None, (), ('source_access_denied',), (), None)
    except Exception:
        result = unavailable('search_host_capability_failed')
    return project(result)


def main():
    serve('search-evidence', tools_list, call_tool)


if __name__ == '__main__':
    main()
