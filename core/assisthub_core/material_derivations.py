"""Host-only persisted derivation fence. No broker or model-facing operation.

The host must call record only for bytes produced by its controlled extractor.
A row is provenance, never a grant: every use also checks both current Core
original-read and separately issued processing tickets. The caller must fence
its MM store epoch independently before and after reads and publication.
"""
from copy import deepcopy
import hashlib

from adapters.capability_contracts import MaterialRef
from .material_authority import canonical


class MaterialDerivations:
    def __init__(self, authority, store):
        self.authority = authority
        self.store = store

    def _check(self, original_query, processing_query, relation, action):
        if action not in ('dispatch', 'resume', 'release'):
            raise PermissionError('derived_action_denied')
        if set(relation) != {'parent', 'child', 'track', 'operation', 'task', 'attempt', 'processing_binding', 'arguments'}:
            raise PermissionError('derived_relation_invalid')
        parent, child = (MaterialRef.from_dict(relation[k]) for k in ('parent', 'child'))
        parent.validate(); child.validate()
        binding = relation['processing_binding']
        current = processing_query.get('binding')
        arguments = relation['arguments']
        if (not isinstance(binding, dict) or not isinstance(current, dict)
                or not isinstance(arguments, dict) or set(arguments) != {'material_ref', 'options'}
                or arguments['material_ref'] != relation['parent']
                or not isinstance(arguments['options'], dict) or 'job_ref' in arguments['options']
                or ('track_id' in arguments['options'] and arguments['options']['track_id'] != relation['track'])):
            raise PermissionError('derived_relation_mismatch')
        def argument_hash(value):
            # Match multimodal.service.arguments_sha256, including Unicode.
            encoded = canonical(value)
            return hashlib.sha256(encoded.encode('utf-8')).hexdigest()
        origin_hash = argument_hash(arguments)
        resume_arguments = deepcopy(arguments)
        resume_arguments['options']['job_ref'] = relation['attempt']
        resume_hash = argument_hash(resume_arguments)
        # The saved epoch identifies the original MM issuance. A recovered
        # invocation must carry a new, independently checked ticket, while all
        # other processing dimensions remain exactly those of the saved row.
        compatible = (isinstance(binding, dict) and isinstance(current, dict)
            and set(binding) == set(current) and 'store_epoch' in binding
            and all(isinstance(b.get('store_epoch'), str) and b['store_epoch'].strip()
                    for b in (binding, current))
            and binding.get('arguments_sha256') == origin_hash
            and current.get('arguments_sha256') in ((origin_hash,) if action == 'dispatch' else (origin_hash, resume_hash))
            and {k:v for k,v in binding.items() if k not in ('store_epoch', 'arguments_sha256')}
                == {k:v for k,v in current.items() if k not in ('store_epoch', 'arguments_sha256')}
            and (action != 'dispatch' or binding['store_epoch'] == current['store_epoch']))
        if (parent.kind != 'original' or child.blob_ref == parent.blob_ref or
                type(relation['track']) is not int or relation['track'] < 0 or
                relation['operation'] != 'extract_audio' or
                binding.get('operation') != 'transcribe_audio' or
                binding.get('material_ref') != relation['parent'] or
                binding.get('principal', {}).get('task') != relation['task'] or
                binding.get('attempt_id') != relation['attempt'] or
                not compatible or
                original_query.get('material') != relation['parent'] or
                original_query.get('binding', {}).get('task') != relation['task']):
            raise PermissionError('derived_relation_mismatch')
        # Lock protects both authority decisions against concurrent revoke. No
        # processing permission is inferred from the read ticket or saved row.
        with self.authority.lock:
            if self.authority.call('check', deepcopy(original_query), None) != {'allowed': True}:
                raise PermissionError('current_material_authority_required')
            query = dict(processing_query, action=action)
            if self.authority.call('processing_release' if action == 'release' else 'processing_check',
                                   query, None) != {'allowed': True}:
                raise PermissionError('current_processing_authority_required')

    def record(self, original_query, processing_query, relation):
        """Trusted extractor host only; idempotent for the exact same relation."""
        with self.authority.lock:
            self._check(original_query, processing_query, relation, 'dispatch')
            self._record_locked(relation)

    def _record_locked(self, relation):
        encoded = canonical(relation)
        with self.store._lock:
            self.store.conn.execute('BEGIN IMMEDIATE')
            try:
                row = self.store.conn.execute(
                    'SELECT relation FROM derived_materials WHERE task=? AND attempt=?',
                    (relation['task'], relation['attempt'])).fetchone()
                if row is not None and row[0] != encoded:
                    raise PermissionError('derived_relation_conflict')
                if row is None:
                    self.store.conn.execute('INSERT INTO derived_materials VALUES (?,?,?)',
                        (relation['task'], relation['attempt'], encoded))
                self.store.conn.execute('COMMIT')
            except BaseException:
                self.store.conn.execute('ROLLBACK')
                raise

    def check(self, original_query, processing_query, relation, *, action):
        self._check(original_query, processing_query, relation, action)
        with self.store._lock:
            row = self.store.conn.execute(
                'SELECT relation FROM derived_materials WHERE task=? AND attempt=?',
                (relation['task'], relation['attempt'])).fetchone()
        if row is None or row[0] != canonical(relation):
            raise PermissionError('derived_relation_missing_or_changed')
        # Recheck after the DB read, including revocation and authority epoch.
        self._check(original_query, processing_query, relation, action)
