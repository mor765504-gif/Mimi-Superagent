"""Native material parsing and explicitly host-authorized media capabilities."""
from adapters.capability_contracts import CapabilityResult, MaterialRef
from adapters.grounding.mcp_server import (
    _reply, bound, project, serve, tool, unavailable, validate_arguments)
from . import host, intake, asr, vision, video


def tools_list():
    material = {'type': 'object', 'description': 'An already retrieved capability/v1 MaterialRef.'}
    options = {'type': 'object'}
    return [tool('inspect_media', 'Inspect controlled original bytes, detected media type and integrity.',
                 {'material_ref': material}, ['material_ref']),
            tool('parse_document', 'Parse native text locally with locators. Sparse/scanned PDF pages use bounded OCR (3 pages/request, 30 pages/call) when the host authorizes Bailian. ' + host.load_pdf_reader()[1],
                 {'material_ref': material, 'options': options}, ['material_ref']),
            tool('transcribe_audio', 'Transcribe authorized audio, including m4a/aac/video tracks when ffmpeg is installed. Long jobs wait internally up to the host limit (default 600 s) and return full text; on timeout retain job_ref and resume with the same material/options. Requires a configured provider and durable host ports.',
                 {'material_ref': material, 'options': options}, ['material_ref']),
            tool('inspect_visual', 'Inspect an authorized image for a question and retain located evidence and uncertainty; requires a configured provider.',
                 {'material_ref': material, 'question': {'type': 'string'}, 'options': options}, ['material_ref', 'question']),
            tool('analyze_video', 'Analyze authorized subtitles, audio and sampled frames with explicit coverage gaps; requires configured media and provider ports.',
                 {'material_ref': material, 'question': {'type': 'string'}, 'options': options}, ['material_ref', 'question'])]


def call_tool(name, arguments, *, host_ctx=None):
    specs = {t['name']: t for t in tools_list()}
    if name not in specs:
        raise ValueError('unknown_tool')
    ctx = host.load_host_context() if host_ctx is None else host.load_host_context(env={}, trusted=host_ctx)
    clean=dict(arguments)
    envelope=clean.pop('_material_turn',None) if ctx.get('material_authority_required') is True else None
    args = validate_arguments(clean, specs[name]['inputSchema'], ctx)
    try:
        material = MaterialRef.from_dict(args['material_ref'])
    except (ValueError, TypeError):
        raise ValueError('invalid_material_ref') from None
    if not bound(ctx) or not callable(ctx.get('resolve_blob')) or ctx.get('blob_root') is None:
        return project(unavailable('host_blob_resolver_unconfigured'))
    from .production import MaterialReadGuard, MaterialAuthorityUnavailable
    guard=None
    try:
        if ctx.get('material_authority_required') is True:
            guard=MaterialReadGuard(ctx['material_authority_broker'],envelope,tool=name,arguments=args,
                owner=ctx['owner_ref'],chat=ctx['chat_id'])
            ctx.update(task_ref=guard.binding['task'],material_read_guard=guard,
                client=None,pdf_ocr_enabled=False)
        registry = ctx.get('material_registry')
        if registry is not None:
            # Host-registered category, never a model-selected data grant.
            ctx['data_category'] = registry.row(material)['category']
        if name == 'inspect_media':
            result = intake.inspect_media(material, host_ctx=ctx)
        elif name == 'parse_document':
            result = host.parse_document(material, args.get('options', {}), host_ctx=ctx)
        elif ctx.get('client') is None or ctx.get('binding', ctx.get('bailian_binding')) is None:
            result = unavailable('bailian_host_binding_unconfigured')
        elif name == 'transcribe_audio':
            result = asr.transcribe_audio(material, args.get('options', {}), host_ctx=ctx, client=ctx['client'])
        elif name == 'inspect_visual':
            result = vision.inspect_visual(material, args['question'], args.get('options', {}), host_ctx=ctx, client=ctx['client'])
        else:
            result = video.analyze_video(material, args['question'], args.get('options', {}), host_ctx=ctx, client=ctx['client'])
    except PermissionError:
        result = CapabilityResult('needs_authorization', None, (), ('media_access_denied',), (), None)
    except MaterialAuthorityUnavailable:
        result = unavailable('current_material_authority_unavailable')
    except Exception:
        result = unavailable('multimodal_host_capability_failed')
    finally:
        if guard is not None:
            # Dispose the invocation even on consumer failure; only a current
            # release decision may hand result data to the caller.
            try:
                guard.release()
            except PermissionError:
                result = CapabilityResult('needs_authorization', None, (), ('media_access_denied',), (), None)
            except MaterialAuthorityUnavailable:
                result = unavailable('current_material_authority_unavailable')
    return project(result)


def main():
    serve('multimodal', tools_list, call_tool)


if __name__ == '__main__':
    main()
