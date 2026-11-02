"""Declarative official source discovery and injected update checking."""
from adapters.capability_contracts import CapabilityResult, SourceProfile
from adapters.grounding.mcp_server import (
    _reply, bound, env_context, project, serve, tool, unavailable, validate_arguments)
from .catalog import load_catalog
from .changes import check_updates


def tools_list():
    return [tool('check_source_updates', 'Compare an authorized official source with its checkpoint and retain located changes.',
                 {'source_id': {'type': 'string'}, 'checkpoint': {'type': 'object'}}, ['source_id']),
            tool('list_source_packs', 'List declared official source packs and their applicable scope; entries do not prove complete retrieval.',
                 {'scope': {'type': 'object'}})]


def call_tool(name, arguments, *, host_ctx=None):
    specs = {t['name']: t for t in tools_list()}
    if name not in specs:
        raise ValueError('unknown_tool')
    ctx = env_context() if host_ctx is None else dict(host_ctx)
    args = validate_arguments(arguments, specs[name]['inputSchema'], ctx)
    if not bound(ctx):
        return project(unavailable())
    try:
        if name == 'list_source_packs':
            catalog = ctx.get('catalog') or load_catalog(ctx.get('pack_dir'))
            result = catalog.resolve(args.get('scope', {}))
        else:
            if any(ctx.get(k) is None for k in ('fetch_port', 'snapshot_sink', 'clock')):
                return project(unavailable('source_update_ports_unconfigured'))
            if callable(ctx.get('resolve_source')):
                profile = ctx['resolve_source'](args['source_id'])
            else:
                catalog = ctx.get('catalog') or load_catalog(ctx.get('pack_dir'))
                matches = [e for e in catalog.entries if e['profile']['source_id'] == args['source_id']]
                if len(matches) != 1:
                    return project(unavailable('source_id_unavailable'))
                profile = SourceProfile.from_dict(matches[0]['profile'])
            result = check_updates(profile, args.get('checkpoint', {}), fetch_port=ctx['fetch_port'],
                                   snapshot_sink=ctx['snapshot_sink'], host_ctx=ctx, clock=ctx['clock'])
    except PermissionError:
        result = CapabilityResult('needs_authorization', None, (), ('source_access_denied',), (), None)
    except Exception:
        result = unavailable('official_source_host_capability_failed')
    return project(result)


def main():
    serve('official-sources', tools_list, call_tool)


if __name__ == '__main__':
    main()
