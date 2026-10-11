"""Native document derivation for one current Share Intake invocation.

Reuse the existing multimodal parser over an exact adopted Core original or
its host-verified worker stage. A stage mapping avoids granting the share
process access to Core's private blobs; the host owns verification and cleanup.
No school grants, provider config, credentials, network, OCR or model fallback.
The caller owns output snapshots; parser text/evidence remain derived data.
"""
from pathlib import Path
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
    def __init__(self, blob_root, binding, chat, *, resolve_original=None):
        root = Path(blob_root)
        if (not root.is_absolute() or root.resolve() != root or not root.is_dir()
                or type(binding) is not HostBinding or not isinstance(chat, str) or not chat.strip()
                or resolve_original is not None and not callable(resolve_original)):
            raise ValueError('document_deriver_trusted_host_required')
        self.root, self.binding, self.chat = root, binding, chat
        self.resolve_original = resolve_original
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
            result = host.parse_document(material, {}, host_ctx=context)
            # Never release even successful text/evidence after current auth ends.
            current()
            return result
        except PermissionError:
            return _refusal('needs_authorization', 'document_current_authority_required')
