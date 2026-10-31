"""Invocation adapter over the existing disk MM store, never a second ledger."""
from contextlib import contextmanager
from copy import deepcopy

from .production import MMJobStore, BoundMMJobStore, MMRecoveryError
from .service import (ProcessingAuthority, ProcessingAuthorityUnavailable,
                      canonical, processing_binding)


class ProcessingJobStore:
    """One real operation spans media conversion and final fenced publication.

    Runner operation scopes reuse that lease; no nested production operation.
    Only existing job metadata carries the immutable origin binding. No ticket,
    envelope or authorization decision is persisted.
    """
    def __init__(self, ctx, material_ref, tool, arguments, envelope):
        if material_ref.kind != 'original':
            raise PermissionError('processing_derived_material_unsupported')
        source = ctx.get('job_store')
        if isinstance(source, BoundMMJobStore):
            if source.material_ref != material_ref:
                raise PermissionError('processing_material_mismatch')
            source = source._store
        if not isinstance(source, MMJobStore):
            raise ProcessingAuthorityUnavailable('processing_mm_store_unconfigured')
        self._raw = source
        self._ctx = ctx
        self.material_ref = material_ref
        self._tool = tool
        self._arguments = deepcopy(arguments)
        self._envelope = envelope
        options = arguments.get('options', {})
        self._resume = options.get('job_ref')
        self.attempt_id = self._resume or ctx.get('attempt_id')
        self._op = None
        self._runner_action = None
        self._dispatch_consumed = False
        self._dispatch_claimed = False
        self._bound = source.for_invocation(material_ref=material_ref, release_result=self._release)

    @contextmanager
    def invocation(self, *, release_only=False):
        if not isinstance(self.attempt_id, str) or not self.attempt_id.strip():
            raise PermissionError('trusted_processing_attempt_required')
        with self._bound.operation(attempt_id=self.attempt_id,
                                   kind='resume' if self._resume else 'start') as op:
            self._op = op
            try:
                binding = processing_binding(self._ctx, self.material_ref, self._tool,
                    self._arguments, self.attempt_id, op.store_epoch)
                origin_arguments = deepcopy(self._arguments)
                origin_arguments.get('mcp_arguments', origin_arguments)['options'].pop('job_ref', None)
                self._origin = processing_binding(self._ctx, self.material_ref, self._tool,
                    origin_arguments, self.attempt_id, op.store_epoch)
                row = self.load(self.attempt_id)
                self._authority = ProcessingAuthority(
                    self._ctx.get('processing_authority'), self._envelope, binding,
                    grant_ttl_s=self._ctx.get('processing_grant_ttl_s', 600))
                self._authority.require('release')
                if release_only and self._tool != 'parse_document':
                    raise PermissionError('processing_operation_unsupported')
                self._check('release' if release_only else
                    'resume' if self._resume or row is not None else 'dispatch')
                yield self
            finally:
                self._op = None
                self._runner_action = None

    def _active(self, attempt_id=None):
        if self._op is None:
            raise MMRecoveryError('mm_operation_required')
        if attempt_id is not None and attempt_id != self.attempt_id:
            raise PermissionError('processing_attempt_mismatch')
        self._raw.guard.assert_epoch(self._op.store_epoch, ready=True)

    def _check(self, action):
        self._active()
        if 'processing_input' in self._arguments:
            self._validate_pdf_parent()
        self._authority.check(action)
        row = self._raw.load(self.attempt_id)
        if row is not None and row[1].get('derived_relation') is not None:
            from adapters.capability_contracts import MaterialRef
            self._validate_row(row)
            self.check_derived_read(MaterialRef.from_dict(row[1]['material_ref']),
                                    self._ctx.get('material_read_guard'), action=action)
        self._active()

    def create_extracted(self, child, relation, guard):
        """Persist the trusted extraction attempt before its first child read.

        This is a provenance/unknown record, not a provider dispatch receipt.
        Existing attempts are never replaced or treated as safe to resubmit.
        """
        from adapters.capability_contracts import ProviderJob
        from .production import MaterialReadGuard, MaterialAuthorityUnavailable
        self._active()
        if type(guard) is not MaterialReadGuard or self._resume or self._tool != 'transcribe_audio':
            raise PermissionError('derived_creation_denied')
        if (relation.get('parent') != self.material_ref.to_dict()
                or relation.get('child') != child.to_dict()
                or relation.get('task') != self._ctx['task_ref']
                or relation.get('attempt') != self.attempt_id
                or relation.get('processing_binding') != self._origin
                or relation.get('arguments') != self._arguments):
            raise PermissionError('derived_child_binding_mismatch')
        guard.check(self.material_ref)
        self._authority.check('dispatch')
        query = dict(original_query=deepcopy(guard.query),
            processing_query=dict(ticket=self._authority._ticket, binding=self._authority.binding),
            relation=deepcopy(relation), action='dispatch')
        try:
            result = guard.client.call_sync('material_derived_check', query, {})
        except Exception:
            raise MaterialAuthorityUnavailable('derived_authority_unavailable') from None
        if result != {'status':'ok', 'data':{'allowed': True}}:
            if isinstance(result, dict) and result.get('status') == 'unavailable':
                raise MaterialAuthorityUnavailable('derived_authority_unavailable')
            raise PermissionError('current_derived_authority_required')
        job = ProviderJob(self._ctx['task_ref'], self.attempt_id, None,
                          'extraction', None, 'unknown', (), ())
        meta = dict(phase='extracted', material_ref=child.to_dict(),
            source_material_ref=self.material_ref.to_dict(),
            processing_binding=deepcopy(self._origin), derived_relation=deepcopy(relation))
        self._validate_row((job, meta))
        if not self._bound.create(job, meta):
            raise PermissionError('derived_attempt_exists')
        self.check_derived_read(child, guard, action='dispatch')

    def check_derived_read(self, child, guard, *, action):
        """Read a persisted child only under the current original and processing grants."""
        from .production import MaterialReadGuard, MaterialAuthorityUnavailable
        if type(guard) is not MaterialReadGuard or action not in ('dispatch', 'resume', 'release'):
            raise PermissionError('current_derived_authority_required')
        self._active()
        row = self._raw.load(self.attempt_id)
        if row is None:
            raise PermissionError('derived_child_attempt_missing')
        job, meta = row
        self._validate_row(row)
        relation = meta.get('derived_relation')
        if (not isinstance(relation, dict) or job.task_ref != self._ctx['task_ref']
                or job.attempt_id != self.attempt_id or relation.get('task') != job.task_ref
                or relation.get('attempt') != job.attempt_id
                or relation.get('parent') != self.material_ref.to_dict()
                or relation.get('child') != child.to_dict()
                or meta.get('material_ref') != child.to_dict()
                or meta.get('source_material_ref') != self.material_ref.to_dict()
                or meta.get('processing_binding') != relation.get('processing_binding')):
            raise PermissionError('derived_child_binding_mismatch')
        guard.check(self.material_ref)
        self._authority.check(action)
        query = dict(original_query=deepcopy(guard.query),
            processing_query=dict(ticket=self._authority._ticket, binding=self._authority.binding),
            relation=deepcopy(relation), action=action)
        try:
            result = guard.client.call_sync('material_derived_check', query, {})
        except Exception:
            raise MaterialAuthorityUnavailable('derived_authority_unavailable') from None
        if result != {'status':'ok', 'data':{'allowed': True}}:
            if isinstance(result, dict) and result.get('status') == 'unavailable':
                raise MaterialAuthorityUnavailable('derived_authority_unavailable')
            raise PermissionError('current_derived_authority_required')
        self._active()

    def _validate_row(self, row):
        expected_manifest = getattr(self, '_pdf_manifest', None)
        if expected_manifest is not None and (row is None
                or canonical(row[1].get('pdf_batches')) != canonical(expected_manifest)):
            raise PermissionError('processing_pdf_manifest_mismatch')
        if row is None:
            return
        job, meta = row
        if 'processing_input' in self._arguments:
            batch = self._arguments['processing_input']
            if canonical(meta.get('processing_input')) != canonical(batch):
                raise PermissionError('processing_pdf_batch_mismatch')
            self._validate_pdf_parent()
        approved_target=meta.get('approved_transcript_target')
        if approved_target != self._arguments.get('options',{}).get('_transcript_target'):
            raise PermissionError('processing_transcript_target_mismatch')
        origin = meta.get('processing_binding')
        # The saved issuance epoch is provenance, not the epoch of a fresh
        # authorization to resume this same job after a legitimate fence.
        if (not isinstance(origin, dict) or set(origin) != set(self._origin)
                or not isinstance(origin.get('store_epoch'), str) or not origin['store_epoch'].strip()):
            raise PermissionError('processing_disk_binding_mismatch')
        original_identity=deepcopy({k:v for k,v in origin.items() if k != 'store_epoch'})
        current_identity=deepcopy({k:v for k,v in self._origin.items() if k != 'store_epoch'})
        rebound=False
        if canonical(original_identity) != canonical(current_identity):
            # A new held native source can reauthorize the same original WAV
            # attempt; only its ephemeral task changes, never owner/bytes/options.
            from .production import PreparedExtractionInvocation, MaterialReadGuard
            preparation=self._ctx.get('extraction_preparation')
            guard=self._ctx.get('material_read_guard')
            old_principal=original_identity.get('principal'); new_principal=current_identity.get('principal')
            if (not self._resume or self._tool!='transcribe_audio' or self.material_ref.mime!='audio/wav'
                    or meta.get('derived_relation') is not None or meta.get('source_material_ref') is not None
                    or type(preparation) is not PreparedExtractionInvocation or type(guard) is not MaterialReadGuard
                    or not isinstance(old_principal,dict) or not isinstance(new_principal,dict)
                    or guard.query.get('material')!=self.material_ref.to_dict()):
                raise PermissionError('processing_disk_binding_mismatch')
            old_task=old_principal.pop('task',None); new_task=new_principal.pop('task',None)
            if (not isinstance(old_task,str) or not old_task or not isinstance(new_task,str) or not new_task
                    or job.task_ref!=old_task or new_task!=self._ctx.get('task_ref')
                    or canonical(original_identity)!=canonical(current_identity)):
                raise PermissionError('processing_disk_binding_mismatch')
            preparation.check()
            rebound=True
        relation = meta.get('derived_relation')
        if relation is not None:
            origin_arguments = deepcopy(self._arguments)
            origin_arguments['options'].pop('job_ref', None)
            if (not isinstance(relation, dict) or relation.get('parent') != self.material_ref.to_dict()
                    or relation.get('child') != meta.get('material_ref')
                    or meta.get('source_material_ref') != self.material_ref.to_dict()
                    or relation.get('processing_binding') != origin
                    or relation.get('arguments') != origin_arguments
                    or relation.get('task') != job.task_ref or relation.get('attempt') != job.attempt_id):
                raise PermissionError('processing_disk_binding_mismatch')
        elif meta.get('material_ref') != self.material_ref.to_dict() or meta.get('source_material_ref') is not None:
            raise PermissionError('processing_disk_binding_mismatch')
        if job.attempt_id != self.attempt_id or (not rebound and job.task_ref != self._ctx['task_ref']):
            raise PermissionError('processing_disk_binding_mismatch')

    def load(self, attempt_id):
        self._active(attempt_id)
        row = self._bound.load(attempt_id)
        self._validate_row(row)
        return row

    def create(self, job, metadata):
        self._active(job.attempt_id)
        if metadata.get('derived_relation') is not None or metadata.get('source_material_ref') is not None:
            raise PermissionError('derived_creation_requires_extractor')
        metadata = dict(metadata, processing_binding=deepcopy(self._origin))
        if self._arguments.get('options',{}).get('_transcript_target') is not None:
            metadata['approved_transcript_target']=deepcopy(self._arguments['options']['_transcript_target'])
        if 'processing_input' in self._arguments:
            metadata['processing_input'] = deepcopy(self._arguments['processing_input'])
        self._validate_row((job, metadata))
        return self._bound.create(job, metadata)

    def save(self, job, metadata):
        self._active(job.attempt_id)
        # JobRunner keeps its original metadata object after create. Recover the
        # immutable field from the existing row, never from a caller's rewrite.
        prior = self.load(job.attempt_id)
        if prior is None:
            raise PermissionError('processing_origin_missing')
        if 'processing_binding' in metadata and canonical(metadata['processing_binding']) != canonical(prior[1]['processing_binding']):
            raise PermissionError('processing_origin_changed')
        for key in ('processing_input', 'pdf_batches', 'derived_relation', 'material_ref', 'source_material_ref', 'approved_transcript_target'):
            if key in prior[1]:
                if key in metadata and canonical(metadata[key]) != canonical(prior[1][key]):
                    raise PermissionError('processing_origin_changed')
                metadata = dict(metadata, **{key: deepcopy(prior[1][key])})
        metadata = dict(metadata, processing_binding=deepcopy(prior[1]['processing_binding']))
        self._validate_row((job, metadata))
        return self._bound.save(job, metadata)

    def _validate_pdf_parent(self):
        batch = self._arguments['processing_input']
        row = self._raw.load(batch['parent_attempt_id'])
        entry = dict(attempt_id=self.attempt_id, processing_input=batch)
        if (row is None or row[1].get('material_ref') != self.material_ref.to_dict()
                or entry not in row[1].get('pdf_batches', [])):
            raise PermissionError('processing_pdf_parent_mismatch')

    def validate_binding(self, material_ref, *, source_material_ref=None):
        self._active()
        if source_material_ref is not None and source_material_ref != self.material_ref.to_dict():
            raise PermissionError('processing_derived_material_unsupported')
        if material_ref == self.material_ref and source_material_ref is None:
            self._bound.validate_binding(material_ref)
            return
        row = self.load(self.attempt_id)
        if row is None or row[1].get('material_ref') != material_ref.to_dict():
            raise PermissionError('processing_derived_material_unsupported')
        self.check_derived_read(material_ref, self._ctx.get('material_read_guard'), action='release')

    @contextmanager
    def operation(self, *, attempt_id, kind):
        self._active(attempt_id)
        if kind not in ('start', 'resume') or self._runner_action is not None:
            raise MMRecoveryError('mm_nested_operation')
        row = self.load(attempt_id)
        prepared = (row is not None and row[1].get('phase') == 'extracted'
                    and row[1].get('derived_relation') is not None and not self._resume)
        action = 'resume' if kind == 'resume' or row is not None and not prepared else 'dispatch'
        self._check(action)
        self._runner_action = action
        try:
            yield self._op
        finally:
            self._runner_action = None

    def claim_dispatch(self, attempt_id):
        self._active(attempt_id)
        if self._runner_action != 'dispatch' or self._resume:
            raise PermissionError('processing_dispatch_denied')
        if self._dispatch_consumed:
            raise PermissionError('processing_dispatch_consumed')
        self._check('dispatch')
        # Consume BEFORE calling the durable claim: an exception may mean the
        # commit succeeded but its acknowledgement was lost. Never clear this
        # marker, retry the claim or send from this invocation on uncertainty.
        self._dispatch_consumed = True
        result = self._bound.claim_dispatch(attempt_id)
        self._dispatch_claimed = True
        return result

    def is_extracted_prepared(self, attempt_id):
        row = self.load(attempt_id)
        return (not self._resume and row is not None and row[1].get('phase') == 'extracted'
                and row[1].get('derived_relation') is not None)

    def start_extracted(self, job, metadata):
        if not self.is_extracted_prepared(job.attempt_id) or not self._dispatch_claimed:
            raise PermissionError('processing_dispatch_denied')
        self.save(job, metadata)

    @contextmanager
    def provider_call(self):
        self.check_provider()
        with self._bound.provider_call():
            yield

    def check_provider(self, action=None):
        if self._runner_action is None or action is not None and action != self._runner_action:
            raise PermissionError('processing_provider_scope_required')
        if self._runner_action == 'dispatch' and not self._dispatch_claimed:
            raise PermissionError('processing_dispatch_claim_unknown')
        self._check(self._runner_action)

    def result_material_ref(self, attempt_id):
        self._active(attempt_id)
        from adapters.capability_contracts import MaterialRef
        row = self.load(attempt_id)
        return MaterialRef.from_dict(row[1]['material_ref']) if row else self.material_ref

    def release_result(self, candidate, *, material_ref, attempt_id, store_epoch):
        self._active(attempt_id)
        if store_epoch != self._op.store_epoch:
            raise PermissionError('processing_epoch_mismatch')
        self.validate_binding(material_ref)
        self.load(attempt_id)  # Recheck immutable disk origin before cached/final release.
        return self._bound.release_result(candidate, material_ref=material_ref,
            attempt_id=attempt_id, store_epoch=store_epoch)

    def _release(self, candidate, *, material_ref, attempt_id, store_epoch):
        # Called inside production publication(epoch), without a JSON transaction.
        self._active(attempt_id)
        self._authority.release()
        row = self.load(attempt_id)
        if row is not None and row[1].get('derived_relation') is not None:
            self.check_derived_read(material_ref, self._ctx.get('material_read_guard'), action='release')
        self._active(attempt_id)
        return candidate

    def release_final(self, candidate):
        row = self.load(self.attempt_id)
        from adapters.capability_contracts import MaterialRef
        ref = MaterialRef.from_dict(row[1]['material_ref']) if row else self.material_ref
        return self.release_result(candidate, material_ref=ref,
            attempt_id=self.attempt_id, store_epoch=self._op.store_epoch)


class ProcessingClient:
    """Exact per-operation provider methods; PDF children require a frozen manifest."""
    def __init__(self, client, store):
        self._client, self._store = client, store
        self.binding, self.usage_sink = client.binding, client.usage_sink

    def validate(self, task, binding, **kwargs):
        self._task(task, binding)
        return self._client.validate(task, binding, **kwargs)

    def _task(self, task, binding):
        if task.get('attempt_id') != self._store.attempt_id:
            raise PermissionError('processing_attempt_mismatch')
        self._store._active(task['attempt_id'])
        if self._store._tool == 'parse_document':
            self._ocr_task(task, binding)
            return
        if self._store._tool == 'inspect_visual':
            self._visual_task(task, binding)
            return
        if self._store._tool != 'transcribe_audio':
            raise PermissionError('processing_operation_unsupported')
        source = task.get('source_material_ref')
        options = deepcopy(self._store._arguments['options'])
        options.pop('job_ref', None)
        row = self._store.load(self._store.attempt_id)
        if row is not None and row[1].get('derived_relation') is not None and source is None:
            raise PermissionError('processing_provider_binding_mismatch')
        if source is not None:
            if (row is None or row[1].get('derived_relation') is None
                    or source != self._store.material_ref.to_dict()
                    or task.get('source_options') != options):
                raise PermissionError('processing_provider_binding_mismatch')
            from adapters.capability_contracts import MaterialRef
            self._store.check_derived_read(MaterialRef.from_dict(row[1]['material_ref']),
                self._store._ctx.get('material_read_guard'), action='dispatch')
            options['track_id'] = 0
        if (task.get('task_ref') != self._store._ctx['task_ref'] or binding != self.binding
                or task.get('model_id') not in ('qwen3-asr-flash', 'qwen3-asr-flash-filetrans')
                or task.get('data_category') != self._store._ctx.get('data_category')
                or canonical(task.get('options', {})) != canonical(options)):
            raise PermissionError('processing_provider_binding_mismatch')

    def _visual_task(self, task, binding):
        # This is deliberately a vision-specific exact payload validator. Do not
        # widen ASR validation, accept arbitrary task attributes, or allow URLs /
        # derived frames. Re-read the controlled original, including its digest.
        import base64
        import json
        from .intake import _load_material
        from .vision import _INSTRUCTIONS
        store = self._store
        ctx = store._ctx
        model = ctx.get('visual_model_id')
        capability = ctx.get('provider_capabilities', {}).get(model, {})
        if (binding != self.binding or binding != ctx.get('bailian_binding')
                or capability.get('protocol') != 'openai_chat'
                or 'image' not in capability.get('input_modalities', ())):
            raise PermissionError('processing_provider_binding_mismatch')
        image, metadata, gaps = _load_material(store.material_ref, host_ctx=ctx)
        if gaps or metadata['media_type'] not in ('png', 'jpeg', 'gif', 'tiff', 'webp'):
            raise PermissionError('processing_material_mismatch')
        options = deepcopy(store._arguments['options'])
        options.pop('job_ref', None)
        inline = 'data:' + metadata['mime'] + ';base64,' + base64.b64encode(image).decode('ascii')
        expected = dict(task_ref=ctx['task_ref'], attempt_id=store.attempt_id,
            model_id=model, data_category=ctx.get('data_category', 'image'), options=options,
            payload={'messages': [
                {'role': 'system', 'content': _INSTRUCTIONS + '\nCapability: vision. Options: '
                    + json.dumps(options, ensure_ascii=False)},
                {'role': 'user', 'content': [
                    {'type': 'text', 'text': store._arguments['question']},
                    {'type': 'image_url', 'image_url': {'url': inline}}]}],
                'max_tokens': capability.get('max_output_tokens'),
                'response_format': {'type': 'json_object'}})
        if canonical(task) != canonical(expected):
            raise PermissionError('processing_provider_binding_mismatch')

    def _ocr_task(self, task, binding):
        # Exact OCR-only scope; the hashes refer to the PNG bytes actually sent.
        # No generic payload, model, URL, prompt or options forwarding.
        import base64
        import hashlib
        from .pdf_ocr import ocr_task, DPI, MAX_PIXELS
        from .intake import _load_material
        store = self._store
        scope = store._arguments.get('processing_input')
        images = getattr(store, '_pdf_images', None)
        if (scope is None or images is None or binding != self.binding
                or binding != store._ctx.get('binding', store._ctx.get('bailian_binding'))
                or scope['raster'] != dict(dpi=DPI, max_pixels=MAX_PIXELS)):
            raise PermissionError('processing_provider_binding_mismatch')
        _, metadata, gaps = _load_material(store.material_ref, host_ctx=store._ctx)
        if gaps or metadata['media_type'] != 'pdf':
            raise PermissionError('processing_material_mismatch')
        pages = [dict(page=page, sha256=hashlib.sha256(raw).hexdigest()) for page, raw in images]
        if canonical(pages) != canonical(scope['pages']):
            raise PermissionError('processing_pdf_page_hash_mismatch')
        options = deepcopy(store._arguments['mcp_arguments']['options'])
        options.pop('job_ref', None)
        expected = ocr_task(images, options, store._ctx, store.attempt_id)
        if canonical(task) != canonical(expected):
            raise PermissionError('processing_provider_binding_mismatch')
        # Decode each actual outgoing image independently of task construction.
        content = task['payload']['messages'][1]['content']
        for index, page in enumerate(pages):
            inline = content[index*2+1]['image_url']['url']
            raw = base64.b64decode(inline.removeprefix('data:image/png;base64,'), validate=True)
            if hashlib.sha256(raw).hexdigest() != page['sha256']:
                raise PermissionError('processing_pdf_page_hash_mismatch')

    def request(self, task, binding):
        self._task(task, binding)
        self._store.check_provider('dispatch')
        return self._client.request(task, binding)

    def submit(self, task, binding):
        if self._store._tool != 'transcribe_audio':
            raise PermissionError('processing_operation_unsupported')
        self._task(task, binding)
        self._store.check_provider('dispatch')
        return self._client.submit(task, binding)

    def poll(self, job_id, binding, **kwargs):
        if self._store._tool != 'transcribe_audio':
            raise PermissionError('processing_operation_unsupported')
        self._store.check_provider('resume')
        row = self._store.load(self._store.attempt_id)
        if row is None or row[0].provider_job_id != job_id or binding != self.binding:
            raise PermissionError('processing_provider_job_mismatch')
        return self._client.poll(job_id, binding, **kwargs)

    def fetch_result(self, url, binding, **kwargs):
        if self._store._tool != 'transcribe_audio':
            raise PermissionError('processing_operation_unsupported')
        self._store.check_provider('resume')
        if binding != self.binding:
            raise PermissionError('processing_provider_binding_mismatch')
        return self._client.fetch_result(url, binding, **kwargs)
