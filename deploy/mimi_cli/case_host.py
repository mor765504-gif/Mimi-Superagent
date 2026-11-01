"""Finite Case/source consumer, installed only by the trusted Core host."""
import base64
import hashlib
import os
from copy import deepcopy
from datetime import datetime, timezone

from assisthub_core import cases, case_persistence as persistence
from assisthub_core.contracts import ContractError, CommandAbort
from assisthub_core.enterprise_auth.policy import Policy
from assisthub_core.service_host import ServiceRejected, ServiceUnavailable
from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings
from deploy.mimi_cli.enterprise_service import EnterpriseService


class CaseHost:
    def __init__(self, store, originals):
        if type(originals) is not EnterpriseService or originals.store is not store or type(originals._native_originals) is not NativeEnterpriseIdentityBindings:
            raise ValueError('case_host_native_originals_required')
        self.store, self.originals = store, originals

    def bind(self, host):
        if host.store is not self.store or self.originals.host is not host:
            raise ValueError('case_host_store_mismatch')
        host.bind_enterprise('enterprise_cases', self.call)
        return self

    def call(self, request):
        from adapters.multimodal.intake import _IntakeError
        if type(request) is not dict or set(request) != {'selector', 'operation', 'args'}:
            raise ContractError('invalid_case_request')
        selector, op, args = request['selector'], request['operation'], request['args']
        if type(selector) is not str or not selector.strip() or type(args) is not dict:
            raise ContractError('invalid_case_request')
        required = {'case_id', 'kind', 'document_id', 'revision', 'citation'}
        allowed = required | ({'offset', 'length'} if op == 'read_source' else set())
        if op not in ('link', 'list', 'read_source') or (set(args) != {'case_id'} if op == 'list' else not required <= set(args) <= allowed):
            raise ContractError('invalid_case_request')
        offset, length = args.get('offset', 0), args.get('length', 262144)
        if op == 'read_source' and (type(offset) is not int or offset < 0 or
                                    type(length) is not int or not 1 <= length <= 262144):
            raise ContractError('invalid_case_source_range')
        if type(args['case_id']) is not str or not args['case_id'].strip():
            raise ContractError('invalid_case_id')
        with self.originals.session_context(selector) as held:
            if held is None:
                raise ServiceRejected('enterprise_session_unavailable')
            source, binding = held
            check = CurrentPolicyProjection(source, binding, Policy, self.originals.clock)
            if not check('case', args['case_id'], 'write' if op == 'link' else 'read'):
                raise ServiceRejected('case_authorization_denied')
            if op == 'list':
                try:
                    with self.store._lock:
                        rows = cases.get_case_relations(self.store.conn, args['case_id'],
                            owner_ref=binding.principal, scope=binding.customer)
                        if not check('case', args['case_id'], 'read'):
                            raise ServiceRejected('case_authorization_denied')
                        return rows
                except CommandAbort as exc:
                    raise ServiceRejected(exc.refusal.reason) from exc
            kind, document, revision = args['kind'], args['document_id'], args['revision']
            if kind not in ('material', 'evidence') or not all(self.originals._original_identifier(x) for x in (document, revision)):
                raise ContractError('invalid_case_target')
            point = self.originals._original_citation(args['citation'])
            if not check('financial_document', document, 'read'):
                raise ServiceRejected('case_target_authorization_denied')
            record = self.originals._original_mappings.get((selector, document, revision, point))
            if record is None:
                raise ServiceUnavailable('case_target_unavailable')
            try:
                self.originals._original_current(selector, source, binding, check, record)
                authority = self.originals._native_originals.material_authority
                ref = record['material'].to_dict()
                entry = dict(owner_ref=binding.principal, scope=binding.customer, material=ref,
                             binding=deepcopy(record['read']['binding']), ticket=record['read']['ticket'])
                mapping = {(kind, document): entry}
                with self.store._lock:
                    conn = self.store.conn
                    conn.execute('BEGIN IMMEDIATE' if op == 'link' else 'BEGIN')
                    try:
                        if op == 'link':
                            self._read_registered(record)
                            result = cases.link_case_object(conn, dict(case_id=args['case_id'], object_kind=kind,
                                object_id=document, relation_type='step', source_ref=None), datetime.now(timezone.utc),
                                owner_ref=binding.principal, scope=binding.customer, authority=authority, host_map=mapping)
                        else:
                            def reader(selected):
                                if selected != ref: raise PermissionError('case_reference_changed')
                                return self._read_registered(record, offset=offset, length=length)
                            data = cases.read_case_material(conn, args['case_id'], kind, document,
                                owner_ref=binding.principal, scope=binding.customer, authority=authority,
                                host_map=mapping, read_target=reader)
                            result = dict(document_id=document, revision=revision, sha256=ref['sha256'],
                                          offset=offset, total_bytes=record['size'], eof=offset+len(data)==record['size'],
                                          data_base64=base64.b64encode(data).decode('ascii'))
                        if not check('case', args['case_id'], 'write' if op == 'link' else 'read') or not check('financial_document', document, 'read'):
                            raise PermissionError('case_current_authority_required')
                        if (authority.call('check', record['read'], None) != {'allowed': True} or
                                authority.call('processing_release', record['processing'], None) != {'allowed': True} or
                                record['registry']._lookup_row(ref['blob_ref'])['material'] != ref):
                            raise PermissionError('case_current_source_required')
                        conn.commit()
                    except BaseException:
                        conn.rollback()
                        raise
                if op == 'read_source':
                    self.originals._original_current(selector, source, binding, check, record)
                return result
            except CommandAbort as exc:
                raise ServiceRejected(exc.refusal.reason) from exc
            except PermissionError as exc:
                raise ServiceRejected(str(exc)) from exc
            except ContractError:
                raise
            except (OSError, ValueError, KeyError, TypeError, _IntakeError) as exc:
                raise ServiceUnavailable('case_source_unavailable') from exc

    @staticmethod
    def _read_registered(record, *, offset=0, length=262144):
        from adapters.multimodal.intake import _open_controlled
        registry, material = record['registry'], record['material']
        if offset > record['size']:
            raise ContractError('invalid_case_source_range')
        path = registry.resolve(material)
        with _open_controlled(path, registry.root) as (stream, directory, filename):
            before = os.fstat(stream.fileno())
            if before.st_size > 100*1024*1024 or before.st_size != record['size']:
                raise PermissionError('case_source_size_invalid')
            digest = hashlib.sha256()
            pieces = []
            pos = 0
            while True:
                chunk = stream.read(262144)
                if not chunk: break
                digest.update(chunk)
                start, end = max(offset, pos), min(offset + length, pos + len(chunk))
                if start < end:
                    pieces.append(chunk[start-pos:end-pos])
                pos += len(chunk)
            data = b''.join(pieces)
            after = os.fstat(stream.fileno())
            path_stat = os.stat(filename, dir_fd=directory, follow_symlinks=False)
            fingerprint = EnterpriseService._original_fingerprint
            if (pos != before.st_size or len(data) != min(length, before.st_size - offset)
                    or digest.hexdigest() != material.sha256.lower()
                    or fingerprint(before) != fingerprint(after) or fingerprint(after) != fingerprint(path_stat)):
                raise PermissionError('case_source_integrity_failed')
            return data
