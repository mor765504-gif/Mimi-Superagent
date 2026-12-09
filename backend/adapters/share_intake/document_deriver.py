"""Native document derivation for one current Share Intake invocation.

Reuse the existing multimodal parser over an exact adopted Core original or
its host-verified worker stage. A stage mapping avoids granting the share
process access to Core's private blobs; the host owns verification and cleanup.
No school grants, provider config, credentials, network, OCR or model fallback.
The caller owns output snapshots; parser text/evidence remain derived data.
"""
from pathlib import Path
import hashlib
import re

from adapters.capability_contracts import CapabilityResult, MaterialRef
from adapters.link_intake.retention import HostBinding
from adapters.multimodal import host


_OUTPUT_GAPS = {
    'transcript': 'transcript_deriver_unconfigured',
    'ocr': 'ocr_deriver_unconfigured',
    'translation': 'translation_deriver_unconfigured',
    'summary': 'summary_deriver_unconfigured',
    'evidence': 'evidence_export_unconfigured',
    'frames': 'frames_deriver_unconfigured',
}

# These describe this host's integration, not a claim about platform login or
# provider pricing. Existing school grants cannot authorize this channel.
_OUTPUT_BLOCKERS = {
    'transcript': ('share_multimodal_host_unwired', ('current_channel_egress_authorization',
        'durable_material_registration', 'bound_job_store_and_release', 'provider_and_budget_configuration')),
    'ocr': ('share_multimodal_host_unwired', ('current_channel_egress_authorization',
        'durable_material_registration', 'bound_job_store_and_release', 'provider_and_budget_configuration')),
    'translation': ('not_implemented', ('translation_deriver', 'target_language_input',
        'authorized_model_configuration')),
    'summary': ('share_deriver_missing', ('share_summary_deriver', 'authorized_model_configuration')),
    'evidence': ('share_deriver_missing', ('share_evidence_exporter',)),
    'frames': ('share_deriver_missing', ('share_frame_deriver',)),
}


def unsupported_outputs_data(outputs):
    """Finite public diagnosis; never expose paths, credentials or parser text."""
    if (not isinstance(outputs, (tuple, list)) or not 0 < len(outputs) <= 7
            or any(type(value) is not str or value not in (*_OUTPUT_BLOCKERS, 'document') for value in outputs)
            or len(set(outputs)) != len(outputs) or all(value == 'document' for value in outputs)):
        return None
    blockers = []
    for output in outputs:
        if output == 'document':
            reason, requirements = 'request_contains_unsupported_outputs', ()
        else:
            reason, requirements = _OUTPUT_BLOCKERS[output]
        blockers.append(dict(output=output, reason=reason, requirements=list(requirements)))
    return dict(requested_outputs=list(outputs), blockers=blockers, operations_started=[])


def _refusal(status, gap):
    return CapabilityResult(status, None, (), (gap,), (), None)


class NativeDocumentDeriver:
    def __init__(self, blob_root, binding, chat, *, resolve_original=None,deadline=None,article_node=None,reddit_comment_scope='loaded_snapshot',resolve_original_endpoint=None):
        root = Path(blob_root)
        if (not root.is_absolute() or root.resolve() != root or not root.is_dir()
                or type(binding) is not HostBinding or not isinstance(chat, str) or not chat.strip()
                or resolve_original is not None and not callable(resolve_original)
                or resolve_original_endpoint is not None and not callable(resolve_original_endpoint)):
            raise ValueError('document_deriver_trusted_host_required')
        self.root, self.binding, self.chat = root, binding, chat
        self.resolve_original = resolve_original
        self.resolve_original_endpoint = resolve_original_endpoint
        self.content_documents={}
        from .article_runtime import configured_node
        self.deadline,self.article_node=deadline,configured_node(article_node)
        if reddit_comment_scope not in ('none','loaded_snapshot'):raise ValueError('reddit_comment_scope_invalid')
        self.reddit_comment_scope=reddit_comment_scope
        info = root.stat()
        self.root_identity = (info.st_dev, info.st_ino)

    def derive(self, material, outputs, *, opaque_ref, binding, authorize):
        if type(binding) is not HostBinding or binding != self.binding:
            return _refusal('needs_authorization', 'document_current_binding_required')
        try:
            if (type(material) is not MaterialRef or not isinstance(opaque_ref, str)
                    or not opaque_ref.strip() or not callable(authorize)):
                raise ValueError()
            material.validate()
            if (material.kind != 'original' or material.source_ref.get('access') not in ('public', 'private')
                    or not re.fullmatch('[0-9a-f]{64}', material.blob_ref)
                    or material.blob_ref != material.sha256.lower()):
                raise ValueError()
        except (ValueError, TypeError):
            return _refusal('unavailable', 'document_original_identity_invalid')

        def current():
            try:
                granted = authorize()
            except Exception:
                granted = False
            if granted is not True:
                raise PermissionError('document_current_authority_required')

        try:
            current()
            if outputs != ('document',):
                if (not isinstance(outputs, tuple) or not outputs
                        or any(not isinstance(value, str) for value in outputs)):
                    return _refusal('unavailable', 'document_outputs_invalid')
                gaps = tuple(dict.fromkeys(_OUTPUT_GAPS.get(value, 'document_outputs_unsupported')
                                           for value in outputs if value != 'document'))
                return CapabilityResult('unavailable', unsupported_outputs_data(outputs), (),
                                        gaps or ('document_outputs_invalid',), (), None)

            def resolve_blob(exact):
                current()
                if exact != material or type(exact) is not MaterialRef:
                    raise PermissionError('document_exact_original_required')
                try:
                    path = (self.root / material.blob_ref if self.resolve_original is None
                            else Path(self.resolve_original(exact)))
                except Exception:
                    raise PermissionError('document_original_lookup_denied') from None
                info = self.root.stat()
                if self.root.resolve() != self.root or (info.st_dev, info.st_ino) != self.root_identity:
                    raise PermissionError('document_blob_root_changed')
                if (not path.is_absolute() or '..' in path.parts or path == self.root
                        or not path.is_relative_to(self.root)):
                    raise PermissionError('document_original_outside_root')
                # The native parser opens controlled descriptors, rejects
                # symlinks and verifies actual bytes against the full original.
                return path

            context = dict(owner_ref=binding.owner, task_ref=binding.task, chat_id=self.chat,
                           blob_root=self.root, resolve_blob=resolve_blob, client=None,
                           pdf_ocr_enabled=False, pdf_reader=host.load_pdf_reader()[0])
            if material.source_ref.get('source') == 'chatgpt' and material.mime == 'text/html':
                from adapters.multimodal.intake import _load_material, _IntakeError
                from adapters.link_intake.providers.chatgpt import transcript_receipt
                try:
                    raw, _, _ = _load_material(material, host_ctx=context)
                    parsed = transcript_receipt(raw.decode('utf-8-sig'))
                    conversation = dict(parsed.result)
                    count = len(conversation['turns'])
                    media_missing = bool(conversation['multimodal'])
                    missing = list(conversation['issues'])
                    if media_missing: missing.append('multimodal_original_not_acquired')
                    completeness = dict(requested_scope='public_share_snapshot',
                        required=['text'] + (['media'] if media_missing else []),
                        text=dict(status='partial' if conversation['issues'] else 'complete',
                                  expected=None if conversation['issues'] else count, observed=count),
                        media=dict(status='partial' if media_missing else 'unknown', expected=None,
                                   observed=0 if media_missing else None),
                        attachments=dict(status='unknown', expected=None, observed=None),
                        source_snapshot_sha256=hashlib.sha256(raw).hexdigest(),
                        missing_reasons=missing)
                    markdown = conversation.pop('markdown')
                    result = CapabilityResult(parsed.status, dict(text=markdown, canonical=conversation,
                        parser='chatgpt_turbo_stream', format='markdown', completeness=completeness),
                        (), tuple(missing), (), None)
                except _IntakeError as exc:
                    result = _refusal(exc.status, exc.gap)
                except (ValueError, UnicodeError):
                    result = _refusal('failed', 'chatgpt_snapshot_unparseable')
            elif (material.source_ref.get('source') in ('wechat','xiaohongshu') and material.mime=='text/html'
                  or material.source_ref.get('source')=='douyin' and material.mime in ('text/html','application/json')
                  or material.source_ref.get('source') in ('x','reddit') and material.mime=='application/json'
                  or material.source_ref.get('source') in ('instagram','bilibili') and material.mime in ('text/html','application/json')):
                from adapters.multimodal.intake import _load_material,_IntakeError
                from adapters.link_intake.providers import wechat,xiaohongshu,x,reddit
                from . import douyin_host
                from .av_content import InstagramDocument,OpusDocument
                from adapters.link_intake.completeness import validate_completeness,required_complete
                source=material.source_ref['source'];module={'wechat':wechat,'xiaohongshu':xiaohongshu,'douyin':douyin_host,'x':x,'reddit':reddit,'instagram':InstagramDocument,'bilibili':OpusDocument}[source]
                source_id=material.source_ref['source_id']
                try:
                    raw,_,_=_load_material(material,host_ctx=context)
                    parse_args={'deadline':self.deadline,'comment_scope':self.reddit_comment_scope} if source=='reddit' else {}
                    parsed=module.parse_original(raw,source_id,**parse_args)
                    completeness=validate_completeness(module.original_completeness(raw,source_id,**parse_args),material.sha256)
                    if source=='x' and completeness['media']['expected'] is not None:
                        completeness['media']['expected']=sum(a['role']=='content' for a in parsed['assets'])
                    canonical={k:parsed[k] for k in ('source','source_id','title','author','published_at','note_type','status_id','thread_scope','comment_scope','comments_complete','observed_comment_ids','more_ranges') if k in parsed}
                    canonical['source_snapshot_sha256']=material.sha256
                    canonical['assets']=[{k:a[k] for k in ('asset_id','candidate_id','position','kind','role') if k in a} for a in parsed['assets']]
                    self.content_documents[material.sha256]=(module,parsed)
                    render_args={'deadline':self.deadline,'node_binary':self.article_node} if source=='x' else {}
                    result=CapabilityResult('ok' if required_complete(completeness) else 'partial',
                        dict(text=module.to_markdown(parsed,**render_args),canonical=canonical,format='markdown',
                            parser=source+'_public_content',completeness=completeness),
                        (),tuple(completeness['missing_reasons']),(),None)
                except _IntakeError as exc:result=_refusal(exc.status,exc.gap)
                except (ValueError,UnicodeError):result=_refusal('unavailable',source+'_snapshot_unparseable')
            elif material.source_ref.get('source')=='claude_artifact':
                from adapters.multimodal.intake import _load_material, _IntakeError
                from adapters.link_intake.errors import ProviderResolutionError
                from adapters.link_intake.providers import claude_artifact
                from adapters.link_intake.completeness import validate_completeness
                try:
                    if material.mime!='text/html' or self.resolve_original_endpoint is None:
                        raise ValueError('artifact_verified_endpoint_required')
                    identity=claude_artifact._identity(material.source_ref.get('url'))
                    source_id=material.source_ref.get('source_id')
                    if identity is None or identity[0]!=source_id:
                        raise ValueError('artifact_original_identity_invalid')
                    raw,_,_=_load_material(material,host_ctx=context)
                    current()
                    endpoint=self.resolve_original_endpoint(material)
                    parsed=claude_artifact.parse_published_artifact(raw,source_id,endpoint)
                    completeness=validate_completeness(claude_artifact.original_completeness(raw,source_id,endpoint),material.sha256)
                    canonical=dict(parsed,source='claude_artifact',scope='public_published_artifact')
                    result=CapabilityResult('partial',dict(text=claude_artifact.to_markdown(parsed),canonical=canonical,
                        parser='claude_published_artifact',format='markdown',completeness=completeness),
                        (),tuple(completeness['missing_reasons']),(),None)
                except _IntakeError as exc:result=_refusal(exc.status,exc.gap)
                except (ProviderResolutionError,ValueError,UnicodeError):
                    result=_refusal('unavailable','claude_artifact_snapshot_unparseable')
            elif material.source_ref.get('source') in ('gemini','claude'):
                from adapters.multimodal.intake import _load_material, _IntakeError
                from adapters.link_intake.errors import ProviderResolutionError
                from adapters.link_intake.completeness import validate_completeness,required_complete
                from adapters.link_intake.providers import gemini,claude
                source=material.source_ref['source'];module=gemini if source=='gemini' else claude
                source_id=material.source_ref['source_id']
                try:
                    raw,_,_=_load_material(material,host_ctx=context)
                    conversation=(module.parse_batchexecute(raw,source_id) if source=='gemini'
                                  else module.parse_snapshot(raw,source_id))
                    completeness=validate_completeness(module.original_completeness(raw,source_id),material.sha256)
                    result=CapabilityResult('ok' if required_complete(completeness) else 'partial',
                        dict(text=module.to_markdown(conversation),canonical=conversation,
                             parser=source+'_public_snapshot',format='markdown',completeness=completeness),
                        (),tuple(completeness['missing_reasons']),(),None)
                except _IntakeError as exc:result=_refusal(exc.status,exc.gap)
                except (ProviderResolutionError,ValueError,UnicodeError):
                    result=_refusal('unavailable',source+'_snapshot_unparseable')
            else:
                result = host.parse_document(material, {}, host_ctx=context)
            # Never release even successful text/evidence after current auth ends.
            current()
            return result
        except PermissionError:
            return _refusal('needs_authorization', 'document_current_authority_required')
