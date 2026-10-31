"""Native material parsing and explicitly host-authorized media capabilities."""
from copy import deepcopy
from dataclasses import replace

from adapters.capability_contracts import CapabilityResult, MaterialRef
from adapters.grounding.mcp_server import (
    _reply, bound, project, serve, tool, unavailable, validate_arguments)
from . import host, intake, asr, vision
from .service import ProcessingAuthorityUnavailable
from .job_store import ProcessingJobStore, ProcessingClient


def tools_list():
    material = {'type': 'object', 'description': 'An already retrieved capability/v1 MaterialRef.'}
    options = {'type': 'object'}
    return [tool('inspect_media', 'Inspect controlled original bytes, detected media type and integrity.',
                 {'material_ref': material}, ['material_ref']),
            tool('parse_document', 'Parse native text locally with locators. Scanned pages report an OCR gap; provider OCR requires independent MM-PROCESS/1 parent and exact batch grants. Retain job_ref to resume the same PDF/options. ' + host.load_pdf_reader()[1],
                 {'material_ref': material, 'options': options}, ['material_ref']),
            tool('transcribe_audio', 'Transcribe original wav/mp3/flac/ogg audio with current MM-PROCESS/1 authority and durable host ports. Extracted m4a/aac/video tracks require a separate processing contract. Long jobs wait up to the host limit (default 600 s); retain job_ref and resume with the same material/options.',
                 {'material_ref': material, 'options': options, 'transcript_target': {'type':'object'}}, ['material_ref']),
            tool('inspect_visual', 'Inspect an original image with current MM-PROCESS/1 authority and durable host ports. Retain job_ref to resume the same question/options without resending. Derived images and video frames are unsupported.',
                 {'material_ref': material, 'question': {'type': 'string'}, 'options': options}, ['material_ref', 'question']),
            tool('analyze_video', 'Video processing is unavailable until separate exact child-attempt processing contracts are wired.',
                 {'material_ref': material, 'question': {'type': 'string'}, 'options': options}, ['material_ref', 'question'])]


def call_tool(name, arguments, *, host_ctx=None):
    specs = {t['name']: t for t in tools_list()}
    if name not in specs:
        raise ValueError('unknown_tool')
    clean=dict(arguments)
    native_extraction=clean.pop('_native_extraction',None)
    native_completion=clean.pop('_native_completion',None)
    if 'transcript_target' in clean:
        return project(unavailable('native_transcript_approval_required'))
    processing_envelope=clean.pop('_processing_turn',None)
    envelope=clean.pop('_material_turn',None)
    options=clean.get('options',{})
    target=options.get('_transcript_target') if isinstance(options,dict) else None
    if target is not None and (native_extraction is None or not isinstance(target,dict) or
            native_completion!={k:target.get(k) for k in ('transcript_id','expected_revision')}):
        return project(unavailable('native_completion_admission_required'))
    if native_completion is not None and (native_extraction is None or name!='transcribe_audio'
            or not isinstance(native_completion,dict) or set(native_completion)!={'transcript_id','expected_revision'}
            or not isinstance(native_completion['transcript_id'],str) or not native_completion['transcript_id'].strip()
            or type(native_completion['expected_revision']) is not int or native_completion['expected_revision']<0
            or not isinstance(target,dict) or native_completion!={k:target.get(k) for k in ('transcript_id','expected_revision')}):
        return project(unavailable('native_completion_admission_required'))
    if native_extraction is not None:
        if host_ctx is not None or name != 'transcribe_audio' or processing_envelope is not None or envelope is not None:
            return project(unavailable('native_extraction_admission_required'))
        from .production import load_native_mcp_context
        try:
            normalized = dict(clean, options=clean.get('options', {}))
            ctx = host.load_host_context(trusted=load_native_mcp_context(native_extraction, normalized))
            clean = normalized
            processing_envelope = native_extraction['processing_envelope']
            envelope = native_extraction['read_envelope']
        except Exception:
            return project(unavailable('native_extraction_admission_required'))
    else:
        ctx = host.load_host_context() if host_ctx is None else host.load_host_context(env={}, trusted=host_ctx)
    args = validate_arguments(deepcopy(clean), specs[name]['inputSchema'], ctx)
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
            # A read ticket never supplies the processing principal or task.
            ctx['material_read_guard']=guard
            if name in ('transcribe_audio', 'inspect_visual'):
                if guard.binding.get('task') != ctx.get('task_ref'):
                    raise PermissionError('processing_read_task_mismatch')
            elif name != 'parse_document':
                ctx['task_ref']=guard.binding['task']
        # Native parsing is local. Provider paths receive only exact processing
        # scopes; video and arbitrary derived attempts remain unsupported.
        if name not in ('transcribe_audio', 'inspect_visual', 'parse_document'):
            ctx.update(client=None,pdf_ocr_enabled=False)
        registry = ctx.get('material_registry')
        if registry is not None:
            # Host-registered category, never a model-selected data grant.
            ctx['data_category'] = registry.row(material)['category']
        if name == 'inspect_media':
            result = intake.inspect_media(material, host_ctx=ctx)
        elif name == 'parse_document':
            # Preserve native parsing (including short text and read-only tasks)
            # before considering the independently authorized OCR branch.
            native_ctx = dict(ctx, client=None, pdf_ocr_enabled=False)
            if guard is not None:
                native_ctx['task_ref'] = guard.binding['task']
            result = host.parse_document(material, args.get('options', {}), host_ctx=native_ctx)
            if ((guard is None or guard.binding.get('task') == ctx.get('task_ref'))
                    and 'needs_ocr' in result.gaps and result.data is not None
                    and result.data.get('media_type') == 'pdf'):
                from .pdf_ocr import PDFProcessing
                normalized = deepcopy(dict(args, options=args.get('options', {})))
                processing = PDFProcessing(ctx, material, normalized, processing_envelope)
                processing_ctx = dict(ctx, pdf_ocr_enabled=True, pdf_processing=processing)
                result = host.parse_document(material, normalized['options'], host_ctx=processing_ctx)
                if processing.started:
                    result = processing.release_final(result)
            if (result.status == 'partial' and 'needs_ocr' in result.gaps
                    and result.data.get('media_type') == 'pdf' and not result.evidence_refs):
                # OCR admission failed, a definite gap rather than an
                # uncertain external outcome (the shared partial projection).
                result = replace(result, status='unavailable')
        elif name == 'analyze_video':
            result = unavailable('processing_derived_attempts_unsupported')
        elif (name == 'transcribe_audio' and native_extraction is not None and
              args.get('options',{}).get('job_ref') and material.mime != 'audio/wav'):
            result = asr.reconcile_unknown_attempt(material,args['options'],host_ctx=ctx,envelope=processing_envelope)
        elif (name == 'transcribe_audio' and native_extraction is not None
              and args.get('options',{}).get('job_ref') and material.mime=='audio/wav'
              and (unknown:=asr.reconcile_unknown_original_wav(material,args['options'],host_ctx=ctx,envelope=processing_envelope)) is not None):
            result=unknown
        elif ctx.get('client') is None or ctx.get('binding', ctx.get('bailian_binding')) is None:
            result = unavailable('bailian_host_binding_unconfigured')
        elif name in ('transcribe_audio', 'inspect_visual'):
            normalized = deepcopy(dict(args, options=args.get('options', {})))
            store = ProcessingJobStore(ctx, material, name, normalized, processing_envelope)
            with store.invocation():
                processing_ctx = dict(ctx, job_store=store, processing_job_store=store)
                client = ProcessingClient(ctx['client'], store)
                if name == 'transcribe_audio':
                    result = asr.transcribe_audio(material, normalized['options'],
                        host_ctx=processing_ctx, client=client)
                else:
                    result = vision.inspect_visual(material, normalized['question'], normalized['options'],
                        host_ctx=processing_ctx, client=client)
                # Includes evidence produced AFTER JobRunner's release callback.
                result = store.release_final(result)
        # Exit the MM attempt/publication guard before making Core IPC.
        if native_completion is not None and result.status == 'ok':
            from .delegated_sender import complete, CompletionUnknown
            from .guard_port import GuardDenied
            socket_path=ctx.get('asr_completion_socket')
            if not isinstance(socket_path,str):
                result=unavailable('asr_completion_unconfigured')
            else:
                try:
                    request=dict(handle=native_extraction['handle'],**native_completion)
                    store=ctx.get('job_store'); registry=ctx.get('material_registry')
                    from collections.abc import Mapping
                    job=result.data.get('job') if isinstance(result.data,Mapping) else None
                    if (store is None or registry is None or material.mime!='audio/wav' or
                            not isinstance(job,Mapping) or not isinstance(job.get('task_ref'),str) or
                            not isinstance(result.job_ref,str)):
                        raise GuardDenied('delegated_original_wav_required')
                    packet=complete(ctx['material_authority_broker'],store=store,registry=registry,
                        original=material,handle=request['handle'],transcript_id=request['transcript_id'],
                        expected_revision=request['expected_revision'],task_ref=job['task_ref'],attempt_id=result.job_ref)
                    if not isinstance(packet,dict) or set(packet)!={'status','data'} or packet['status']!='ok':
                        raise GuardDenied('delegated_commit_denied')
                    receipt=packet['data']
                    if receipt == {'outcome':'conflict'}:
                        result=CapabilityResult('failed',None,(),('asr_attempt_intent_conflict',),(),result.job_ref)
                    elif receipt == {'outcome':'revision_conflict'}:
                        result=CapabilityResult('failed',None,(),('asr_transcript_revision_conflict',),(),result.job_ref)
                    elif receipt == {'outcome':'invalid_audio_bounds'}:
                        result=CapabilityResult('failed',None,(),('asr_audio_bounds_invalid',),(),result.job_ref)
                    elif (not isinstance(receipt,dict) or set(receipt)!={'outcome','transcript_id','revision'}
                            or receipt['outcome'] not in ('saved','replayed')
                            or receipt['transcript_id']!=native_completion['transcript_id']
                            or type(receipt['revision']) is not int or receipt['revision']<1):
                        result=CapabilityResult('unknown',None,(),('asr_completion_outcome_unknown',),(),result.job_ref)
                    else:
                        result=replace(result,data=dict(result.data,transcript_receipt=receipt))
                except GuardDenied:
                    result=CapabilityResult('needs_authorization',None,(),('asr_completion_rejected',),(),result.job_ref)
                except CompletionUnknown:
                    result=CapabilityResult('unknown',None,(),('asr_completion_outcome_unknown',),(),result.job_ref)
                except Exception:
                    result=CapabilityResult('unknown',None,(),('asr_completion_outcome_unknown',),(),result.job_ref)
    except PermissionError:
        result = CapabilityResult('needs_authorization', None, (), ('media_access_denied',), (), None)
    except ProcessingAuthorityUnavailable:
        result = unavailable('current_processing_authority_unavailable')
    except MaterialAuthorityUnavailable:
        result = unavailable('current_material_authority_unavailable')
    except Exception as error:
        from .production import MMRecoveryError
        result = (CapabilityResult(error.status,None,(),(error.gap,),(),None)
                  if isinstance(error,MMRecoveryError)
                  else unavailable('multimodal_host_capability_failed'))
    finally:
        if guard is not None:
            # Dispose the invocation even on consumer failure; only a current
            # release decision may hand result data to the caller.
            try:
                guard.release()
            except PermissionError:
                if result.status != 'unknown':
                    result = CapabilityResult('needs_authorization', None, (), ('media_access_denied',), (), None)
            except MaterialAuthorityUnavailable:
                if result.status != 'unknown':
                    result = unavailable('current_material_authority_unavailable')
    return project(result)


def main():
    serve('multimodal', tools_list, call_tool)


if __name__ == '__main__':
    main()
