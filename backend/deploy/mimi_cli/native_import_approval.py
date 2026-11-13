"""Trusted native import approval port. No browser credentials or SQL are accepted.

Native provider contract (trusted host only): request_read(*, native_binding,
material_ref) -> Core material read query; request_processing(*, native_binding,
material_ref, pages, document_id) -> Core MM processing query. Each must obtain
its own explicit, distinct native approval. Returned queries never go on wire.
The actual UI26 PDF source issuer must register the same exact AttachmentMaterials
MaterialRef on the held native source; ordinary school-lark issue cannot do so.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import stat
import threading
import uuid
from contextvars import ContextVar
from deploy.mimi_cli.invocation_authority import import_operation

from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
from assisthub_core.enterprise_auth.policy import Policy
from assisthub_core.material_authority import canonical


def _key(value):
    return type(value) is str and re.fullmatch(r'[A-Za-z0-9_-]{1,160}', value) is not None


@dataclass(frozen=True)
class ImportContext:
    binding: object
    native_binding: dict
    material_ref: dict
    document_id: str
    pages: tuple
    read_query: dict
    processing_query: dict
    check: object


class NativeImportApprovalPort:
    """Host-only staged requests, current checks and fenced commit context.

    provider is deployment-supplied and is never constructed from HTTP data.
    State is volatile preparation only; F02-J owns durable import receipts.
    """
    def __init__(self, *, bindings, materials, provider=None, action_verifier=None, clock=None):
        self.bindings, self.materials, self.provider = bindings, materials, provider
        self.action_verifier = action_verifier
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._operation = ContextVar('finance_import_operation', default=None)
        self._requests = {}
        self._lock = threading.RLock()

    @staticmethod
    def _result(row):
        return {'version': 'c-f/1.0', 'outcome': 'success', 'reason': None,
                'payload': {'request_id': row['id'], 'state': row['state'],
                            'document_id': row['document_id'], 'pages': list(row['pages']),
                            'original': {'sha256': row['ref']['sha256'], 'mime': row['ref']['mime'],
                                         'bytes': row['bytes']}}}

    @contextmanager
    def _current(self, selector, upload_key, expected=None):
        with self.bindings.session_context(selector) as ctx:
            if ctx is None:
                raise PermissionError('current_enterprise_session_required')
            source, binding = ctx
            current = source.current()
            profile = source.native_profile()
            if current is None or current.binding != binding or not _key(upload_key) or not profile:
                raise PermissionError('current_enterprise_session_required')
            policy_check = CurrentPolicyProjection(source, binding, Policy, self.clock)
            operation = self._operation.get()
            if operation is None or not policy_check('enterprise_finance', operation, 'execute'):
                raise PermissionError('current_finance_operation_denied')
            check = lambda kind, key, action: (
                policy_check('enterprise_finance', operation, 'execute') and policy_check(kind, key, action))
            if not check('enterprise', 'context', 'read'):
                raise PermissionError('current_enterprise_context_denied')
            from adapters.multimodal.ui26_materials import MaterialsError
            try:
                row = self.materials._row((binding.principal, profile, binding.session), upload_key)
            except MaterialsError as exc:
                raise PermissionError('current_original_unavailable') from exc
            if row['status'] == 'cancelled':
                from adapters.multimodal.ui26_materials import accepted_finance_metadata
                try:
                    row=accepted_finance_metadata(self.materials,(binding.principal,profile,binding.session),upload_key,binding.customer)
                except (ValueError,PermissionError,OSError) as exc:
                    raise PermissionError('current_original_unavailable') from exc
            elif row['status'] not in ('registered', 'bound') or not row['material_ref']:
                raise PermissionError('current_original_unavailable')
            ref = json.loads(row['material_ref'])
            from adapters.capability_contracts import MaterialRef
            material = MaterialRef.from_dict(ref)
            material.validate()
            if (material.kind != 'original' or material.mime != 'application/pdf' or
                    row['content_sha256'] != material.sha256 or type(row['bytes']) is not int or row['bytes'] < 1):
                raise PermissionError('current_pdf_original_required')
            native = dict(self.bindings._entries[selector][0])
            native_row = self.bindings.material_authority._grant(native)
            identity = (binding.customer, binding.principal, profile, binding.session, binding.generation,
                        canonical(native), canonical(ref), row['bytes'])
            if expected is not None and identity != expected:
                raise PermissionError('enterprise_original_changed')
            yield source, binding, native, native_row, ref, row['bytes'], check, identity

    @import_operation('import_prepare')
    def prepare(self, selector, *, upload_key, request_key, pages):
        if (not _key(request_key) or type(pages) is not list or not pages or
                any(type(p) is not int or p < 1 for p in pages) or pages != sorted(set(pages))):
            raise ValueError('invalid_import_request')
        with self._lock, self._current(selector, upload_key) as current:
            _, binding, _, _, ref, size, check, identity = current
            stable = json.dumps([binding.customer, binding.principal, identity[2], ref], sort_keys=True, separators=(',', ':'))
            document_id = 'upload-' + hashlib.sha256(stable.encode()).hexdigest()[:32]
            if not check('financial_document', document_id, 'write'):
                raise PermissionError('enterprise_import_write_denied')
            for existing in self._requests.values():
                if existing['identity'][:3] == identity[:3] and existing['request_key'] == request_key:
                    if existing['identity'][6] != identity[6] or existing['pages'] != tuple(pages):
                        raise ValueError('request_key_conflict')
                    if existing['identity'] != identity or existing['selector'] != selector:
                        raise PermissionError('fresh_authority_recovery_required')
                    return self._result(existing)
            request_id = self._stable_request_id(binding,identity[2],upload_key,request_key,ref,pages)
            if request_id in self._requests:
                raise ValueError('request_identity_collision')
            record = dict(id=request_id, selector=selector, upload_key=upload_key, request_key=request_key,
                          identity=identity, ref=ref, bytes=size, pages=tuple(pages), document_id=document_id,
                          state='AWAITING_READ', read=None, processing=None)
            self._requests[request_id] = record
            return self._result(record)

    @staticmethod
    def _stable_request_id(binding, profile, upload_key, request_key, ref, pages):
        payload=['finance-import-request/1',binding.customer,binding.principal,profile,
                 upload_key,request_key,ref,pages]
        return hashlib.sha256(canonical(payload).encode('utf-8')).hexdigest()[:32]

    def _validate_rebound_original(self, binding, identity, ref, size, upload_key, request_key, pages):
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.ui26_materials import DocumentRegistry
        from assisthub_core.enterprise_finance.jobs import _initial_import_identity
        material=MaterialRef.from_dict(ref);material.validate()
        projected=dict(customer=binding.customer,principal=binding.principal,profile=identity[2],
                       session=binding.session,generation=binding.generation)
        intent=dict(upload_key=upload_key,material=ref,pages=pages)
        # Use 294's exact canonical full-ref and owner-scoped blob validation.
        _initial_import_identity(projected,request_key,intent,'status-rebind')
        owner=canonical([binding.principal,identity[2]])
        documents=self.materials.registry_root / hashlib.sha256(owner.encode()).hexdigest() / 'documents'
        if not documents.is_dir() or documents.resolve()!=documents:
            raise PermissionError('current_original_registry_required')
        registry=DocumentRegistry(documents,owner)
        if registry.row(material)['material']!=ref:
            raise PermissionError('current_original_registry_required')
        try:
            info=os.stat(registry.resolve(material),follow_symlinks=False)
        except OSError as exc:
            raise PermissionError('current_original_unavailable') from exc
        if not stat.S_ISREG(info.st_mode) or info.st_size!=size:
            raise PermissionError('current_original_unavailable')
        with self.materials.store._lock:
            blob=self.materials.store.conn.execute('SELECT media_type,bytes FROM blobs WHERE sha256=?',(material.sha256,)).fetchone()
        if blob is None or blob[0]!='application/pdf' or blob[1]!=size:
            raise PermissionError('current_original_adoption_required')

    @import_operation('import_status')
    def rebind_status(self, selector, *, upload_key, request_key, pages):
        """Rebind current trusted metadata only; do not issue approval or parse.

        UNKNOWN deliberately does not assert that a prior prepare existed.
        Previously uncommitted intents are not durable, and no secret/ticket is
        stored. A subsequent explicit approval rechecks current write policy.
        """
        if (not _key(request_key) or type(pages) is not list or not 1<=len(pages)<=10 or
                any(type(p) is not int or p<1 for p in pages) or pages!=sorted(set(pages))):
            raise ValueError('invalid_import_request')
        with self._lock, self._current(selector,upload_key) as current:
            _,binding,_,_,ref,size,_,identity=current
            from adapters.multimodal.ui26_materials import accepted_finance_metadata
            row = self.materials._row((binding.principal,identity[2],binding.session),upload_key)
            if row['status']=='cancelled':
                accepted_finance_metadata(self.materials,(binding.principal,identity[2],binding.session),
                    upload_key,binding.customer,request_key=request_key,pages=pages)
            self._validate_rebound_original(binding,identity,ref,size,upload_key,request_key,pages)
            for existing in self._requests.values():
                if existing['identity'][:3]==identity[:3] and existing['request_key']==request_key:
                    if existing['identity'][6]!=identity[6] or existing['pages']!=tuple(pages) or existing['upload_key']!=upload_key:
                        raise ValueError('request_key_conflict')
                    if existing['identity']!=identity or existing['selector']!=selector:
                        raise PermissionError('fresh_authority_recovery_required')
                    return {'request_id':existing['id'],'state':'UNKNOWN'}
            request_id=self._stable_request_id(binding,identity[2],upload_key,request_key,ref,pages)
            if request_id in self._requests:
                raise ValueError('request_identity_collision')
            stable=json.dumps([binding.customer,binding.principal,identity[2],ref],sort_keys=True,separators=(',',':'))
            document_id='upload-'+hashlib.sha256(stable.encode()).hexdigest()[:32]
            self._requests[request_id]=dict(id=request_id,selector=selector,upload_key=upload_key,
                request_key=request_key,identity=identity,ref=ref,bytes=size,pages=tuple(pages),
                document_id=document_id,state='AWAITING_READ',read=None,processing=None,status_rebound=True)
            return {'request_id':request_id,'state':'UNKNOWN'}

    def _record(self, selector, request_id):
        record = self._requests.get(request_id) if _key(request_id) else None
        if record is None or record['selector'] != selector:
            raise PermissionError('current_import_request_required')
        return record

    def _read_valid(self, row, native, native_row, ref):
        q = row['read']
        if (type(q) is not dict or set(q) != {'ticket','binding','material','action'} or
                q['binding'] != native or q['material'] != ref or q['action'] != 'read'):
            return False
        authority = self.bindings.material_authority
        ticket = authority.tickets.get(q['ticket'])
        if not (ticket is not None and ticket['connection'] is native_row['connection'] and
                ticket['binding'] == native and ticket['material'] == canonical(ref) and ticket['action'] == 'read'):
            return False
        # _current holds the existing reentrant authority fence and lock. Use
        # Core's current-read contract directly, never a nested owner-socket call.
        return authority.call('check', q, None) == {'allowed': True}

    def _processing_valid(self, row, native, ref):
        q = row['processing']
        if type(q) is not dict or set(q) != {'ticket','binding','action'} or q['action'] != 'release':
            return False
        pb = q['binding']
        if type(pb) is not dict or pb.get('material_ref') != ref or pb.get('operation') != 'parse_document':
            return False
        arguments = dict(material_ref=ref, pages=list(row['pages']), document_id=row['document_id'])
        digest = hashlib.sha256(json.dumps(arguments, sort_keys=True, separators=(',', ':'),
                                           ensure_ascii=False).encode('utf-8')).hexdigest()
        if pb.get('arguments_sha256') != digest:
            return False
        ticket = self.bindings.material_authority.processing._ticket(q['ticket'], pb)
        return ticket is not None and ticket['source_binding'] == native and 'release' in ticket['actions']

    @import_operation('import_action_scope')
    def action_scope(self, selector, *, request_id, action):
        if action not in ('read', 'processing'):
            raise ValueError('invalid_finance_action')
        with self._lock:
            row = self._record(selector, request_id)
            if row['state'] != ('AWAITING_READ' if action == 'read' else 'AWAITING_PROCESSING'):
                raise ValueError('approval_state_mismatch')
            with self._current(selector, row['upload_key'], row['identity']) as current:
                _, binding, native, native_row, ref, _, check, identity = current
                if 'ui26_native' not in native_row:
                    raise PermissionError('current_ui26_native_source_required')
                if not check('financial_document', row['document_id'], 'write'):
                    raise PermissionError('enterprise_import_write_denied')
                if action == 'processing' and not self._read_valid(row, native, native_row, ref):
                    raise PermissionError('current_native_read_required')
                return dict(action=action, request_id=request_id, customer=binding.customer,
                    principal=binding.principal, profile=identity[2], session_id=binding.session,
                    generation=binding.generation, material_ref=ref, pages=list(row['pages']),
                    document_id=row['document_id'])

    def _approve(self, selector, request_id, kind, authenticated_action):
        with self._lock:
            row = self._record(selector, request_id)
            required = 'AWAITING_READ' if kind == 'read' else 'AWAITING_PROCESSING'
            if row['state'] != required:
                raise ValueError('approval_state_mismatch')
            from deploy.mimi_cli.ui26_finance_action_journal import NativeFinanceActionVerifier
            from deploy.mimi_cli.ui26_finance_approval import UI26FinanceTypedApprovalProvider
            if (type(self.provider) is not UI26FinanceTypedApprovalProvider or
                    type(self.action_verifier) is not NativeFinanceActionVerifier or
                    self.action_verifier.authority is not self.bindings.material_authority or
                    self.provider.source is not self.bindings.material_authority.ui26_native_source or
                    self.provider.source.finance_journal is not self.action_verifier.journal):
                raise RuntimeError('native_approval_provider_unconfigured')
            with self._current(selector, row['upload_key'], row['identity']) as current:
                _, _, native, native_row, ref, _, check, _ = current
                if not check('financial_document', row['document_id'], 'write'):
                    raise PermissionError('enterprise_import_write_denied')
                if kind == 'processing' and not self._read_valid(row, native, native_row, ref):
                    raise PermissionError('current_native_read_required')
                scope = dict(action=kind, request_id=request_id, customer=current[1].customer,
                    principal=current[1].principal, profile=current[7][2], session_id=current[1].session,
                    generation=current[1].generation, material_ref=ref, pages=list(row['pages']),
                    document_id=row['document_id'])
                self.action_verifier.verify(native_row, scope, authenticated_action)
            # Native provider can block or use UDS; no Core fence held here.
            if kind == 'read':
                proof = self.provider.request_read(native_binding=native, material_ref=ref, pages=row['pages'], document_id=row['document_id'], authenticated_action=authenticated_action)
            else:
                proof = self.provider.request_processing(native_binding=native, material_ref=ref,
                    pages=row['pages'], document_id=row['document_id'], authenticated_action=authenticated_action)
            with self._current(selector, row['upload_key'], row['identity']) as current:
                _, _, native, native_row, ref, _, check, _ = current
                if not check('financial_document', row['document_id'], 'write'):
                    raise PermissionError('enterprise_import_write_denied')
                row[kind] = proof
                valid = (self._read_valid(row, native, native_row, ref) if kind == 'read' else
                         self._read_valid(row, native, native_row, ref) and self._processing_valid(row, native, ref))
                if not valid:
                    row[kind] = None
                    raise PermissionError('current_native_approval_required')
                row['state'] = 'AWAITING_PROCESSING' if kind == 'read' else 'APPROVED'
                return self._result(row)

    @import_operation('import_approve_read')
    def request_read(self, selector, *, request_id, authenticated_action):
        return self._approve(selector, request_id, 'read', authenticated_action)

    @import_operation('import_approve_processing')
    def request_processing(self, selector, *, request_id, authenticated_action):
        return self._approve(selector, request_id, 'processing', authenticated_action)

    @import_operation('import_status')
    def status(self, selector, *, request_id):
        with self._lock:
            row = self._record(selector, request_id)
            with self._current(selector, row['upload_key'], row['identity']) as current:
                if row.get('status_rebound') and row['state']=='AWAITING_READ' and row['read'] is None:
                    self._validate_rebound_original(current[1],current[7],current[4],current[5],row['upload_key'],row['request_key'],list(row['pages']))
                    return {'version':'c-f/1.0','outcome':'success','reason':None,
                            'payload':{'request_id':row['id'],'state':'UNKNOWN'}}
                if not current[6]('financial_document', row['document_id'], 'write'):
                    raise PermissionError('enterprise_import_write_denied')
                if row['state'] in ('AWAITING_PROCESSING', 'APPROVED'):
                    if not self._read_valid(row, current[2], current[3], current[4]):
                        raise PermissionError('current_native_read_required')
                if row['state'] == 'APPROVED' and not self._processing_valid(row, current[2], current[4]):
                    raise PermissionError('current_processing_authority_required')
                return self._result(row)

    @contextmanager
    def effect_context(self, selector, *, request_id):
        """F02-P consumer executes parser and Store transaction inside this scope."""
        token = self._operation.set('import_commit')
        try:
            with self._effect_context(selector, request_id=request_id) as context:
                yield context
        finally:
            self._operation.reset(token)

    @contextmanager
    def _effect_context(self, selector, *, request_id):
        with self._lock:
            row = self._record(selector, request_id)
            if row['state'] != 'APPROVED':
                raise PermissionError('current_native_approvals_required')
            with self._current(selector, row['upload_key'], row['identity']) as current:
                _, binding, native, native_row, ref, _, check, _ = current
                if (not check('financial_document', row['document_id'], 'write') or
                        not self._read_valid(row, native, native_row, ref) or
                        not self._processing_valid(row, native, ref)):
                    raise PermissionError('current_native_approvals_required')
                yield ImportContext(binding, native, ref, row['document_id'], row['pages'],
                                    row['read'], row['processing'], check)
                if not check('enterprise_finance', 'import_commit', 'execute'):
                    raise PermissionError('current_finance_operation_denied')
