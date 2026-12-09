"""Host-only enterprise adapters over Core's existing writer.

The trusted session context must fence its binding, policy and effect for the
whole context lifetime. This module does not authenticate a selector or create
that fence. Its caller supplies those host capabilities explicitly.

Host callable contract: finance accepts question/revision and exports a bound
answer by revision/idempotencyKey; explicit document/fact requests remain
supported. Natural questions require trusted selector/answerer callbacks and
registered durable tables. get_minutes
takes transcript_id and revision; minutes_generator(snapshot)
returns the M02-N section mapping. It is a trusted host callable, never supplied
by a socket request. The host owns the authorization fence and transaction.
Confirmation requires current Policy grants on the immutable meeting_action
proposal (write for confirmation, read for receipts). The host session context
must fence lifecycle and authorization through transaction commit.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import hashlib
import json
import os
import threading
import time
import uuid

from assisthub_core.contracts import ContractError
from assisthub_core.service_host import ServiceRejected, ServiceUnavailable
from assisthub_core.enterprise_auth.policy import Policy
from assisthub_core.enterprise_finance.jobs import save_revision
from assisthub_core.enterprise_finance.repository import SQLiteRepository, CurrentEvidenceUnavailable
from assisthub_core.enterprise_meetings.transcript import Segment, revision_payload, save_revision_result
from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository

FINANCE_STORAGE = {
    'finance_answer_bindings': {'customer', 'principal', 'session', 'generation', 'revision', 'digest', 'binding_json'},
    'finance_export_receipts': {'customer', 'principal', 'session', 'generation', 'request_key', 'fingerprint', 'revision', 'export_id', 'payload', 'digest'},
}

def _finance_storage_ready(conn):
    primary_keys = {
        'finance_answer_bindings': ('customer', 'principal', 'session', 'generation', 'revision', 'digest', 'binding_json'),
        'finance_export_receipts': ('customer', 'principal', 'session', 'generation', 'request_key'),
    }
    for table, columns in FINANCE_STORAGE.items():
        rows = list(conn.execute('PRAGMA table_info(' + table + ')'))
        if ({row[1] for row in rows} != columns or any(not row[3] for row in rows)
                or tuple(row[1] for row in sorted((r for r in rows if r[5]), key=lambda r: r[5])) != primary_keys[table]):
            return False
    return True

# Recovery uses the same Core Store; only table presence is a prerequisite.
_RECOVERY_TABLES = frozenset(('finance_documents','finance_revisions','finance_edit_receipts',
                              'finance_jobs','finance_attempts','blobs'))


def _recovery_storage_ready(store):
    with store._lock:
        names = {row[0] for row in store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return _RECOVERY_TABLES <= names


FINANCE = frozenset(('download', 'list_materials', 'get_revision', 'revise', 'answer', 'export',
                     'original_open', 'original_read', 'original_release', 'revision_status', 'revision_resume'))
FINANCE = FINANCE | frozenset(('import_prepare', 'import_action_scope', 'import_approve_read', 'import_approve_processing', 'import_status', 'import_commit'))
MEETINGS = frozenset(('load_transcript', 'save_transcript', 'get_minutes', 'confirm_action', 'receipt', 'receipt_by_key'))


def _text(x):
    return type(x) is str and bool(x) and x == x.strip()


def _fields(value, names):
    if not isinstance(value, dict) or set(value) != set(names):
        raise ContractError('invalid_enterprise_arguments')


def _result(version, payload):
    return dict(version=version, outcome='success', payload=payload, reason=None)


@contextmanager
def _transaction(store):
    with store._lock:
        conn = store.conn
        if conn.in_transaction:
            raise RuntimeError('enterprise_requires_outermost_core_transaction')
        conn.execute('BEGIN IMMEDIATE')
        try:
            yield conn
            conn.execute('COMMIT')
        except BaseException:
            conn.execute('ROLLBACK')
            raise


class EnterpriseService:
    def __init__(self, store, session_context, *, material_listing=None, finance_key=None,
                 clock=None, lifecycle_status=None, minutes_generator=None,
                 finance_selector=None, finance_answerer=None, finance_revision_selector=None, finance_recovery_resolver=None, native_import_port=None):
        if not callable(session_context):
            raise ValueError('trusted_session_context_required')
        if material_listing is not None and not callable(material_listing):
            raise ValueError('invalid_material_listing')
        if finance_key is not None and not callable(finance_key):
            raise ValueError('invalid_finance_key_resolver')
        if lifecycle_status is not None and not callable(lifecycle_status):
            raise ValueError('invalid_lifecycle_status_provider')
        if minutes_generator is not None and not callable(minutes_generator):
            raise ValueError('invalid_minutes_generator')
        if any(x is not None and not callable(x) for x in (finance_selector, finance_answerer)):
            raise ValueError('invalid_finance_question_callbacks')
        if finance_revision_selector is not None and not callable(finance_revision_selector):
            raise ValueError('invalid_finance_revision_selector')
        self.finance_revision_selector = finance_revision_selector
        if finance_recovery_resolver is not None and not callable(finance_recovery_resolver):
            raise ValueError('invalid_finance_recovery_resolver')
        self.finance_recovery_resolver = finance_recovery_resolver
        self.finance_selector, self.finance_answerer = finance_selector, finance_answerer
        self.native_import_port = native_import_port
        self.store, self.session_context = store, session_context
        self.material_listing, self.finance_key = material_listing, finance_key
        self.lifecycle_status = lifecycle_status
        self.minutes_generator = minutes_generator
        self.host = None
        self.handlers = {}
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._original_mappings = {}
        self._original_handles = {}
        self._revision_sources = {}
        from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings
        self._native_originals = getattr(session_context, '__self__', None)
        if type(self._native_originals) is NativeEnterpriseIdentityBindings:
            self._native_originals.add_original_listener(self._original_invalidate)
        else:
            self._native_originals = None

    def bind(self, host):
        if host.store is not self.store:
            raise ValueError('enterprise_requires_core_store')
        domains = ('enterprise_finance', 'enterprise_meetings', 'enterprise_access')
        if self._native_originals is not None:
            domains += ('enterprise_cases',)
        if any(domain in host.enterprise_hosts for domain in domains):
            raise ValueError('duplicate_enterprise_host_binding')
        self.handlers = {'finance': lambda r: self.call('finance', r),
                         'meetings': lambda r: self.call('meetings', r)}
        host.bind_enterprise('enterprise_finance', self.handlers['finance'])
        host.bind_enterprise('enterprise_meetings', self.handlers['meetings'])
        host.bind_enterprise('enterprise_access', self.read_context)
        self.host = host
        if self._native_originals is not None:
            from deploy.mimi_cli.case_host import CaseHost
            CaseHost(self.store, self).bind(host)
        return self

    def _lifecycle(self, domain, operation):
        if self.lifecycle_status is None:
            return None
        try:
            status = self.lifecycle_status(domain, operation)
        except Exception as exc:
            raise ServiceUnavailable('enterprise_lifecycle_unavailable') from exc
        if status is not None and status not in ('paused', 'retired', 'failed'):
            raise ServiceUnavailable('enterprise_lifecycle_invalid')
        return status

    def _enforce_lifecycle(self, domain, operation):
        status = self._lifecycle(domain, operation)
        if status is not None:
            raise ServiceUnavailable('enterprise_action_' + status + ':' + operation)

    def _operations(self, selector=None):
        # Availability describes configured host paths, not per-object permission
        # or a guarantee that a particular document/provider request succeeds.
        with self.store._lock:
            tables = {row[0] for row in self.store.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            storage_ready = _finance_storage_ready(self.store.conn)
        bound = {d: self.host is not None and
                 self.host.enterprise_hosts.get('enterprise_' + d) is self.handlers.get(d)
                 for d in ('finance', 'meetings')}
        finance = bound['finance'] and callable(self.finance_key) and {'finance_documents', 'finance_revisions'} <= tables
        meetings = bound['meetings'] and 'enterprise_transcript_revisions' in tables
        from assisthub_core.enterprise_finance import jobs
        configured = {
            'list_materials': bound['finance'] and (callable(self.material_listing) or self.native_import_port is not None),
            'get_revision': finance,
            'revise': finance,
            'revise_cell': finance and 'finance_edit_receipts' in tables and callable(getattr(jobs, 'edit_cell', None)),
            # The consumer asks natural questions and exports a saved answer.
            # F02-Q's fact-ID primitive alone is not that host callable.
            'answer': finance and 'finance_jobs' in tables and storage_ready and callable(self.finance_selector) and callable(self.finance_answerer),
            'export': finance and 'finance_jobs' in tables and storage_ready and callable(self.finance_selector) and callable(self.finance_answerer),
            'load_transcript': meetings, 'save_transcript': meetings,
            'get_minutes': meetings and 'enterprise_minutes' in tables and callable(self.minutes_generator),
            'confirm_action': meetings and {'enterprise_minutes', 'meeting_action_intents', 'tasks', 'task_events'} <= tables,
            'receipt': meetings and 'meeting_action_intents' in tables,
            'receipt_by_key': meetings and 'meeting_action_intents' in tables,
        }
        recovery_storage_ready = None
        if self.finance_recovery_resolver is not None:
            recovery_storage_ready = _recovery_storage_ready(self.store)
            enabled = finance and self._native_originals is not None and callable(self.finance_revision_selector) and recovery_storage_ready
            configured.update({'revision_status':enabled,'revision_resume':enabled})
        if self._native_originals is not None:
            configured.update({name:(any(key[0]==selector for key in self._original_mappings) or any(key[0]==selector for key in self._revision_sources)) for name in
                               ('original_open','original_read','original_release')})
        result = {}
        for operation, available in configured.items():
            domain = 'finance' if operation in FINANCE or operation == 'revise_cell' else 'meetings'
            lifecycle_op = 'revise' if operation == 'revise_cell' else operation
            if operation in ('revision_status','revision_resume') and recovery_storage_ready is False:
                result[operation] = 'unconfigured'
            else:
                result[operation] = self._lifecycle(domain, lifecycle_op) or ('available' if available else 'unconfigured')
        return result

    @staticmethod
    def _capability(operations, names):
        states = [operations[name] for name in names]
        for state in ('available', 'failed', 'paused', 'retired'):
            if state in states:
                return state
        return 'unconfigured'

    def read_context(self, request):
        _fields(request, ('selector', 'operation', 'args'))
        if not _text(request['selector']) or request['operation'] != 'read_context':
            raise ContractError('invalid_enterprise_request')
        _fields(request['args'], ())
        with self.session_context(request['selector']) as context:
            if context is None:
                raise ServiceRejected('enterprise_session_unavailable')
            source, binding = context
            if type(binding.generation) is not int or not 1 <= binding.generation <= 9007199254740991:
                raise ServiceRejected('enterprise_generation_invalid')
            from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
            check = CurrentPolicyProjection(source, binding, Policy, self.clock)
            if not check('enterprise', 'context', 'read'):
                raise ServiceRejected('enterprise_authorization_denied')
            operations = self._operations(request['selector'])
            meeting_permissions = {op: check('enterprise_meetings', op, 'execute') for op in MEETINGS}
            permissions = {op: check('enterprise_finance', op, 'execute') for op in FINANCE}
            capabilities = dict(finance=self._capability(operations, ('list_materials', 'get_revision', 'revise')),
                                meetings=self._capability(operations, ('load_transcript', 'save_transcript')),
                                browser='unconfigured')
            if not check('enterprise', 'context', 'read'):
                raise ServiceRejected('enterprise_authorization_denied')
            return dict(version='enterprise-context/1', session_id=binding.session,
                        customer_id=binding.customer, principal_id=binding.principal,
                        generation=binding.generation, capabilities=capabilities, operations=operations,
                        permissions=dict(finance=permissions, meetings=meeting_permissions))

    def open_watch(self, selector):
        from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings
        bindings = getattr(self.session_context, '__self__', None)
        if type(bindings) is not NativeEnterpriseIdentityBindings:
            raise ServiceUnavailable('enterprise_watch_unconfigured')
        request = {'selector':selector, 'operation':'read_context', 'args':{}}
        try:
            return bindings.subscribe(selector, lambda:self.read_context(request), self.clock)
        except PermissionError as exc:
            raise ServiceRejected(str(exc)) from exc
        except RuntimeError as exc:
            raise ServiceUnavailable(str(exc)) from exc

    def call(self, domain, request):
        if domain != 'finance':
            return self._call(domain, request)
        _fields(request, ('selector', 'operation', 'args'))
        if request['operation'] not in FINANCE or not isinstance(request['args'], dict) or not _text(request['selector']):
            raise ContractError('invalid_enterprise_request')
        from deploy.mimi_cli.invocation_authority import finance_operation
        try:
            with finance_operation(self.session_context, request['selector'], request['operation'], self.clock):
                pass
            result = self._call(domain, request)
            with finance_operation(self.session_context, request['selector'], request['operation'], self.clock):
                pass
            return result
        except PermissionError as exc:
            raise ServiceRejected('current_finance_operation_denied') from exc

    def _call(self, domain, request):
        _fields(request, ('selector', 'operation', 'args'))
        selector, op, args = request['selector'], request['operation'], request['args']
        if domain not in ('finance','meetings'):
            raise ContractError('invalid_enterprise_domain')
        if not _text(selector) or not isinstance(args, dict) or not isinstance(op, str) or op not in (FINANCE if domain == 'finance' else MEETINGS):
            raise ContractError('invalid_enterprise_request')
        if domain == 'finance' and op.startswith('import_'):
            # The port acquires its own session fence; do not nest flock leases.
            port = self.native_import_port
            if port is None:
                raise ServiceUnavailable('enterprise_import_unconfigured')
            try:
                if op == 'import_prepare':
                    _fields(args, ('upload_key', 'request_key', 'pages'))
                    return port.prepare(selector, **args)
                if op == 'import_status' and set(args) == {'upload_key','request_key','pages'}:
                    from deploy.mimi_cli.finance_first_import import status_intent
                    return _result('c-f/1.0',status_intent(self,port,selector,args))
                if op == 'import_action_scope':
                    _fields(args, ('request_id', 'action'))
                    return _result('c-f/1.0', port.action_scope(selector, **args))
                if op in ('import_approve_read', 'import_approve_processing'):
                    _fields(args, ('request_id', 'authenticated_action'))
                    return (port.request_read(selector, **args) if op == 'import_approve_read'
                            else port.request_processing(selector, **args))
                _fields(args, ('request_id',))
                if op == 'import_status':
                    current=port.status(selector, **args)
                    if current['payload']['state'] != 'APPROVED': return current
                if op in ('import_commit','import_status'):
                    from deploy.mimi_cli.finance_first_import import execute
                    return _result('c-f/1.0',execute(self,port,selector,args['request_id'],op))
                raise ServiceUnavailable('enterprise_import_unconfigured')
            except PermissionError as exc:
                raise ServiceRejected('enterprise_import_denied') from exc
            except (ValueError, KeyError, TypeError) as exc:
                raise ContractError('invalid_enterprise_import') from exc
            except RuntimeError as exc:
                raise ServiceUnavailable('enterprise_import_unavailable') from exc
        # A context is created only by trusted host configuration, never JSON.
        with self.session_context(selector) as context:
            if context is None:
                raise ServiceRejected('enterprise_session_unavailable')
            source, binding = context
            try:
                from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
            except ImportError as exc:
                raise ServiceUnavailable('enterprise_policy_projection_unconfigured') from exc
            document_check = CurrentPolicyProjection(source, binding, Policy, self.clock)
            from deploy.mimi_cli.invocation_authority import meeting_operation_allowed
            def operation_allowed():
                return (document_check('enterprise_finance', op, 'execute') if domain == 'finance'
                        else meeting_operation_allowed(document_check, op))
            if not operation_allowed():
                raise ServiceRejected('current_' + domain + '_operation_denied')
            check = lambda kind, key, action: operation_allowed() and document_check(kind, key, action)
            self._enforce_lifecycle(domain, op)
            if domain == 'finance' and op in ('original_open','original_read','original_release'):
                return self._original_call(selector, source, binding, check, op, args)
            if domain == 'finance' and op in ('revision_status','revision_resume'):
                return self._revision_owner_call(selector,source,binding,check,op,args)
            if op in ('confirm_action', 'receipt', 'receipt_by_key'):
                return self._confirmation(binding, check, op, args)
            if op == 'list_materials':
                _fields(args, ())
                if self.material_listing is None and self.native_import_port is None:
                    raise ServiceUnavailable('enterprise_material_listing_unconfigured')
                items = self.material_listing(binding.customer) if self.material_listing is not None else []
                if not isinstance(items, list):
                    raise ServiceUnavailable('enterprise_material_listing_invalid')
                visible = []
                for item in items:
                    if (not isinstance(item, dict) or set(item) != {'document_id', 'title', 'revision'}
                            or not all(_text(item[k]) for k in item)):
                        raise ServiceUnavailable('enterprise_material_listing_invalid')
                    if check('financial_document', item['document_id'], 'read'):
                        visible.append(dict(item))
                seen = {item['document_id'] for item in visible}
                for (sel, document, revision), record in tuple(self._revision_sources.items()):
                    if sel != selector or record['binding'] != binding or document in seen:
                        continue
                    try:
                        self._revision_processing_current(selector,source,binding,check,document,record,require_write=False)
                        key=self.finance_key(binding.customer,document)
                        with self.store._lock:
                            current=self.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(key,)).fetchone()
                        if current is None or current[0] != revision:
                            continue
                        title=record['material'].original_name
                        if not _text(title):
                            continue
                        visible.append(dict(document_id=document,title=title,revision=revision)); seen.add(document)
                    except (PermissionError,KeyError,ValueError,TypeError):
                        continue
                self._enforce_lifecycle(domain, op)
                # Re-evaluate the assembled rows at one fresh response-time instant.
                # Policy checks share that instant, rather than request-start time.
                final_now = self.clock()
                final_check = CurrentPolicyProjection(source, binding, Policy, lambda: final_now)
                visible = [item for item in visible
                           if final_check('financial_document', item['document_id'], 'read')]
                return _result('c-f/1.0', visible)
            if domain == 'finance' and op == 'download':
                import base64
                from assisthub_core.enterprise_finance.answers import SQLiteRevisionReader
                from assisthub_core.enterprise_finance.exports import export
                _fields(args, ('export_id',))
                if not _text(args['export_id']): raise ContractError('invalid_export_id')
                try:
                    with _transaction(self.store) as conn:
                        scope=(binding.customer,binding.principal,binding.session,binding.generation)
                        row=conn.execute('SELECT revision,payload,digest FROM finance_export_receipts WHERE customer=? AND principal=? AND session=? AND generation=? AND export_id=?', (*scope,args['export_id'])).fetchone()
                        if row is None: raise ValueError('missing_export')
                        revision,raw,digest=row
                        bindings=conn.execute('SELECT binding_json FROM finance_answer_bindings WHERE customer=? AND principal=? AND session=? AND generation=? AND revision=?',(*scope,revision)).fetchall()
                        if len(bindings)!=1: raise ValueError('missing_or_ambiguous_binding')
                        saved=json.loads(bindings[0][0]); document=saved['document_id']
                        def permission(request):
                            allowed=(check('financial_document',request['object']['id'],request['action']) and
                                     self._revision_authorized(conn,selector,source,binding,check,request['object']['id'],revision))
                            return dict(version='c-a/1.0',request=request,outcome='allow' if allowed else 'deny',reason=None if allowed else 'denied')
                        reader=SQLiteRevisionReader(SQLiteRepository(self.store,caller_owned=True),self.finance_key)
                        current=export(reader,permission,customer=binding.customer,principal=binding.principal,document=document,revision=revision,fact_ids=saved['fact_ids'])
                        if bytes(raw)!=current or hashlib.sha256(current).hexdigest()!=digest: raise ValueError('export_evidence_changed')
                        self._enforce_lifecycle('finance',op)
                        if not check('financial_document',document,'read') or not check('financial_document',document,'export'): raise PermissionError('denied')
                        return _result('c-f/1.0',dict(export_id=args['export_id'],revision=revision,data=base64.b64encode(current).decode('ascii'),sha256=digest))
                except PermissionError as exc: raise ServiceRejected('enterprise_authorization_denied') from exc
                except CurrentEvidenceUnavailable as exc: raise ServiceUnavailable('enterprise_finance_evidence_unavailable') from exc
                except (ValueError,KeyError,TypeError) as exc: raise ContractError('invalid_export') from exc
            if domain == 'finance' and op in ('answer', 'export') and 'document_id' not in args:
                try:
                    answer_binding = {}
                    with _transaction(self.store) as conn:
                        result = self._finance_question(conn, selector, source, binding, check, op, args, answer_binding=answer_binding)
                        self._enforce_lifecycle(domain, op)
                    if op == 'answer' and self.finance_revision_selector is not None:
                        self._revision_original_after_answer(selector, binding, result['payload'], answer_binding['digest'])
                    return result
                except PermissionError as exc:
                    raise ServiceRejected('enterprise_authorization_denied') from exc
                except CurrentEvidenceUnavailable as exc:
                    raise ServiceUnavailable('enterprise_finance_evidence_unavailable') from exc
                except (ValueError, KeyError, TypeError) as exc:
                    raise ContractError('invalid_or_stale_enterprise_revision') from exc
            id_field = 'document_id' if domain == 'finance' else 'transcript_id'
            obj = args.get(id_field)
            if not _text(obj):
                raise ContractError('invalid_enterprise_object')
            kind = 'financial_document' if domain == 'finance' else 'transcript'
            action = 'write' if op in ('revise', 'save_transcript', 'get_minutes') else ('export' if op == 'export' else 'read')
            if not check(kind, obj, action):
                raise ServiceRejected('enterprise_authorization_denied')
            try:
                revision_record = None
                if (domain == 'finance' and op == 'revise' and self.finance_revision_selector is not None
                        and set(args) == {'document_id', 'revision', 'cell', 'text', 'request_key'}):
                    revision_record = self._revision_source(selector, source, binding, check, obj, args)
                with _transaction(self.store) as conn:
                    if domain == 'finance':
                        result = self._finance(conn, selector, source, binding, check, op, obj, args)
                        revision_job = None
                        if revision_record is not None:
                            revision_job = self._revision_begin(conn, selector, source, binding, check, obj,
                                                                result['payload'], revision_record)
                    else:
                        result = self._meeting(conn, binding.customer, check, op, obj, args)
                    self._enforce_lifecycle(domain, op)
                    if not check(kind, obj, action):
                        raise ServiceRejected('enterprise_authorization_denied')
                    self._enforce_lifecycle(domain, op)
                if domain == 'finance' and revision_record is not None:
                    with _transaction(self.store) as conn:
                        self._revision_produce(conn, selector, source, binding, check, obj,
                                               result['payload'], revision_record, revision_job)
                return result
            except PermissionError as exc:
                raise ServiceRejected('enterprise_authorization_denied') from exc
            except CurrentEvidenceUnavailable as exc:
                raise ServiceUnavailable('enterprise_finance_evidence_unavailable') from exc
            except (ValueError, KeyError, TypeError) as exc:
                raise ContractError('invalid_or_stale_enterprise_revision') from exc

    def _revision_authorized(self, conn, selector, source, binding, check, document, revision):
        key = self.finance_key(binding.customer, document)
        rows = conn.execute("SELECT job_key FROM finance_jobs WHERE document_id=? AND revision=? AND state='complete'", (key, revision)).fetchall()
        if any(row[0].startswith('first-import/1:') for row in rows):
            record = self._revision_sources.get((selector,document,revision))
            if record is None or record['binding'] != binding:
                return False
            try:
                self._revision_processing_current(selector,source,binding,check,document,record,require_write=False)
                return True
            except (PermissionError, ValueError, KeyError, TypeError):
                return False
        if not any(row[0].startswith('reviewed:') for row in rows):
            return True  # Existing non-producer evidence retains its own contract.
        records = [r for (sel, doc, _, _), r in self._original_mappings.items()
                   if sel == selector and doc == document and r['binding'] == binding]
        pending = self._revision_sources.get((selector, document, revision))
        if pending is not None: records.append(pending)
        if not records:
            return False
        identity = lambda r: (r['native'],r['read'],r['processing'],r['material'],r['registry'])
        if any(identity(r) != identity(records[0]) for r in records[1:]):
            return False
        expected = self._revision_job_key(binding,document,revision,records[0]['material'].to_dict())
        if not any(row[0] == expected for row in rows):
            return False
        try:
            self._revision_processing_current(selector, source, binding, check, document, records[0], require_write=False)
            return True
        except (PermissionError, ValueError, KeyError, TypeError):
            return False

    def _revision_source(self, selector, source, binding, check, document, args):
        # A committed edit receipt is replayed by the existing edit port. It
        # must never start another attempt or require the retired base revision.
        if not _text(args.get('request_key')):
            raise ContractError('invalid_edit_request_key')
        key = json.dumps([binding.customer, args['request_key']], ensure_ascii=False, separators=(',', ':'))
        with self.store._lock:
            prior = self.store.conn.execute('SELECT 1 FROM finance_edit_receipts WHERE request_key=?', (key,)).fetchone()
        if prior:
            return None
        records = [r for (sel, doc, rev, _), r in self._original_mappings.items()
                   if (sel, doc, rev) == (selector, document, args['revision'])]
        if not records:
            raise ServiceUnavailable('enterprise_revision_source_unconfigured')
        record = records[0]
        identity = lambda r: (r['native'],r['read'],r['processing'],r['material'],r['registry'])
        if any(identity(candidate) != identity(record) for candidate in records[1:]):
            raise ServiceUnavailable('enterprise_revision_source_ambiguous')
        self._original_current(selector, source, binding, check, record)
        return record

    def _revision_processing_current(self, selector, source, binding, check, document, record, *, require_write=True):
        a = self._native_originals.material_authority
        entry = self._native_originals._entries.get(selector)
        current = source.current()
        if current is None or current.binding != binding or entry is None or entry[0] != record['native']:
            raise PermissionError('current_enterprise_source_required')
        grant = a._grant(record['native'])
        ticket = a.processing._ticket(record['processing']['ticket'], record['processing']['binding'])
        if (ticket is None or ticket['source_binding'] != record['native'] or ticket['connection'] is not grant['connection']
                or not check('financial_document', document, 'read')
                or (require_write and not check('financial_document', document, 'write'))
                or a.call('check', record['read'], None) != {'allowed': True}
                or a.call('processing_release', record['processing'], None) != {'allowed': True}):
            raise PermissionError('current_original_approval_required')

    @staticmethod
    def _revision_job_key(binding, document, revision, material):
        identity = [binding.customer,binding.principal,binding.session,binding.generation,
                    document,revision,'reviewed_revision',material]
        return 'reviewed:' + hashlib.sha256(json.dumps(identity,ensure_ascii=False,sort_keys=True,
                                                       separators=(',',':')).encode()).hexdigest()

    def _revision_owner_call(self,selector,source,binding,check,op,args):
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.ui26_materials import DocumentRegistry
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        _fields(args,('document_id','revision','request_key'))
        if any(not self._original_identifier(args[k]) for k in ('document_id','revision','request_key')):
            raise ContractError('invalid_revision_recovery_request')
        document,revision,request_key=(args[k] for k in ('document_id','revision','request_key'))
        self._enforce_lifecycle('finance',op)
        if not check('enterprise','context','read') or not check('financial_document',document,'read'):
            raise ServiceRejected('enterprise_authorization_denied')
        if op=='revision_resume' and not check('financial_document',document,'write'):
            raise ServiceRejected('enterprise_authorization_denied')
        if self._native_originals is None or not callable(self.finance_recovery_resolver) or not callable(self.finance_revision_selector) or not callable(self.finance_key):
            raise ServiceUnavailable('enterprise_revision_recovery_unconfigured')
        if not _recovery_storage_ready(self.store):
            raise ServiceUnavailable('enterprise_revision_recovery_unconfigured')
        def check_receipt():
            with self.store._lock:
                if not _recovery_storage_ready(self.store):
                    raise ServiceUnavailable('enterprise_revision_recovery_unconfigured')
                scoped=json.dumps([binding.customer,request_key],ensure_ascii=False,separators=(',',':'))
                receipt=SQLiteRepository(self.store).lookup_edit(scoped)
                try:key=self.finance_key(binding.customer,document)
                except Exception as exc:raise ServiceUnavailable('enterprise_finance_key_unavailable') from exc
                if not _text(key):raise ServiceUnavailable('enterprise_finance_key_unavailable')
                current=self.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(key,)).fetchone()
                if (type(receipt) is not dict or receipt.get('request_key')!=scoped or receipt.get('document_id')!=key
                        or receipt.get('applied') is not True or receipt.get('revision')!=revision or current is None or current[0]!=revision):
                    raise ContractError('invalid_or_stale_enterprise_revision')
        check_receipt()
        try:
            capability=self.finance_recovery_resolver(binding=binding,document_id=document,revision=revision,request_key=request_key)
        except PermissionError as exc:
            raise ServiceRejected('enterprise_authorization_denied') from exc
        except Exception as exc:
            raise ServiceUnavailable('enterprise_revision_recovery_unconfigured') from exc
        if (type(capability) is not dict or set(capability)!={'material','read_query','processing_query','registry'} or
                type(capability['material']) is not dict or type(capability['read_query']) is not dict or
                type(capability['processing_query']) is not dict or type(capability['registry']) is not DocumentRegistry or
                set(capability['read_query'])!={'ticket','binding','material','action'} or
                set(capability['processing_query'])!={'ticket','binding','action'} or
                any(not _text(capability[k]['ticket']) or type(capability[k]['binding']) is not dict or
                    type(capability[k]['action']) is not str for k in ('read_query','processing_query')) or
                type(capability['read_query']['material']) is not dict or
                capability['read_query']['action']!='read' or capability['processing_query']['action']!='release'):
            raise ServiceUnavailable('enterprise_revision_recovery_unconfigured')
        try:
            ref=MaterialRef.from_dict(capability['material']);ref.validate()
        except Exception as exc:
            raise ServiceUnavailable('enterprise_revision_recovery_unconfigured') from exc
        if source.current() is None or source.current().binding!=binding or not check('enterprise','context','read') or not check('financial_document',document,'read') or (op=='revision_resume' and not check('financial_document',document,'write')):
            raise ServiceRejected('enterprise_authorization_denied')
        self._enforce_lifecycle('finance',op);check_receipt()
        try:
            result=self._reconcile_revision_held(selector,source,binding,check,document,request_key,
                capability['material'],capability['read_query'],capability['processing_query'],capability['registry'],op=='revision_resume',ref,lifecycle_op=op)
        except (PermissionError,KeyError) as exc:
            raise ServiceRejected('enterprise_authorization_denied') from exc
        except ServiceUnavailable:
            raise
        except Exception as exc:
            raise ServiceUnavailable('enterprise_revision_recovery_unavailable') from exc
        self._enforce_lifecycle('finance',op)
        if not check('enterprise','context','read') or not check('financial_document',document,'read') or (op=='revision_resume' and not check('financial_document',document,'write')):
            raise ServiceRejected('enterprise_authorization_denied')
        try:
            entry=self._native_originals._entries.get(selector)
            if entry is None or capability['registry'].row(ref)['material']!=ref.to_dict():
                raise PermissionError('current_original_registry_required')
            self._revision_processing_current(selector,source,binding,check,document,
                dict(native=entry[0],read=capability['read_query'],processing=capability['processing_query']),
                require_write=op=='revision_resume')
            with self.store._lock:
                blob=self.store.conn.execute('SELECT media_type,bytes FROM blobs WHERE sha256=?',(ref.sha256.lower(),)).fetchone()
            if blob is None or blob[0]!='application/pdf' or type(blob[1]) is not int or blob[1]<=0:
                raise PermissionError('current_original_adoption_required')
        except (PermissionError,ValueError,KeyError,TypeError) as exc:
            raise ServiceRejected('enterprise_authorization_denied') from exc
        check_receipt()
        import re
        if (type(result) is not dict or result.get('revision')!=revision or type(result.get('attempt')) is not int or result['attempt']!=1 or
                (result.get('state')=='UNKNOWN' and (set(result)!={'state','revision','attempt'})) or
                (result.get('state')=='COMPLETE' and (set(result)!={'state','revision','attempt','digest'} or
                  type(result.get('digest')) is not str or re.fullmatch('[0-9a-f]{64}',result['digest']) is None)) or
                result.get('state') not in ('UNKNOWN','COMPLETE')):
            raise ServiceUnavailable('enterprise_revision_recovery_invalid')
        return _result('c-f/1.0',dict(document_id=document,revision=revision,request_key=request_key,
            attempt=result['attempt'],state=result['state'],evidence_digest=result.get('digest')))

    def reconcile_revision(self, selector, *, document_id, request_key, material,
                           read_query, processing_query, registry, resume=False):
        """Trusted host-only reconciliation; running is UNKNOWN, never auto-resumed."""
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.ui26_materials import DocumentRegistry
        from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.answers import evidence_digest
        if (self._native_originals is None or not callable(self.finance_revision_selector) or
                not self._original_identifier(document_id) or not _text(request_key) or type(resume) is not bool or
                type(registry) is not DocumentRegistry):
            raise ServiceUnavailable('enterprise_revision_recovery_unconfigured')
        ref=MaterialRef.from_dict(material);ref.validate()
        if ref.kind!='original' or ref.mime!='application/pdf':raise PermissionError('original_pdf_required')
        with self.session_context(selector) as context:
            if context is None: raise PermissionError('current_enterprise_source_required')
            source,binding=context
            operation = 'revision_resume' if resume else 'revision_status'
            document_check=CurrentPolicyProjection(source,binding,Policy,self.clock)
            check=lambda kind,key,action: (document_check('enterprise_finance',operation,'execute') and document_check(kind,key,action))
            if not check('enterprise','context','read'):
                raise PermissionError('current_finance_operation_denied')
            return self._reconcile_revision_held(selector,source,binding,check,document_id,request_key,material,read_query,processing_query,registry,resume,ref)

    def _reconcile_revision_held(self,selector,source,binding,check,document_id,request_key,material,read_query,processing_query,registry,resume,ref,*,lifecycle_op=None):
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        from assisthub_core.enterprise_finance.answers import evidence_digest
        if ref.kind!='original' or ref.mime!='application/pdf':raise PermissionError('original_pdf_required')
        entry=self._native_originals._entries.get(selector)
        if entry is None:raise PermissionError('current_enterprise_source_required')
        native=entry[0]
        if (type(read_query) is not dict or set(read_query)!={'ticket','binding','material','action'} or
                read_query['binding']!=native or read_query['material']!=material or read_query['action']!='read' or
                type(processing_query) is not dict or set(processing_query)!={'ticket','binding','action'} or
                processing_query['action']!='release' or type(processing_query['binding']) is not dict or
                processing_query['binding'].get('operation')!='parse_document' or
                processing_query['binding'].get('material_ref')!=material or
                registry.owner not in (binding.principal,json.dumps([binding.principal,native['profile']],ensure_ascii=False,sort_keys=True,separators=(',',':')))):
            raise PermissionError('original_registration_binding_mismatch')
        if registry.row(ref)['material']!=ref.to_dict():raise PermissionError('original_registry_mismatch')
        record={'binding':binding,'native':dict(native),'read':json.loads(json.dumps(read_query)),
                'processing':json.loads(json.dumps(processing_query)),'document':document_id,
                'material':ref,'registry':registry}
        self._revision_processing_current(selector,source,binding,check,document_id,record,require_write=resume)
        with _transaction(self.store) as conn:
            blob=conn.execute('SELECT media_type,bytes FROM blobs WHERE sha256=?',(ref.sha256.lower(),)).fetchone()
            if blob is None or blob[0]!='application/pdf' or type(blob[1]) is not int or blob[1]<=0:
                raise PermissionError('current_original_adoption_required')
            repo=SQLiteRepository(self.store,caller_owned=True)
            scoped=json.dumps([binding.customer,request_key],ensure_ascii=False,separators=(',',':'))
            receipt=repo.lookup_edit(scoped)
            key=self.finance_key(binding.customer,document_id)
            if receipt is None or receipt['document_id']!=key:
                raise PermissionError('current_revision_receipt_required')
            revision=receipt['revision']; record['revision']=revision
            current=conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?',(key,)).fetchone()
            if current is None or current[0]!=revision:raise PermissionError('current_revision_required')
            job_key=self._revision_job_key(binding,document_id,revision,material)
            row=conn.execute('SELECT document_id,revision,attempt,state,result_json FROM finance_jobs WHERE job_key=?',(job_key,)).fetchone()
            if row is None or row[0]!=key or row[1]!=revision or row[2]!=1:
                raise PermissionError('original_revision_attempt_required')
            attempt=conn.execute('SELECT state FROM finance_attempts WHERE job_key=? AND attempt=?',(job_key,row[2])).fetchone()
            if attempt is None or attempt[0]!=row[3]:raise PermissionError('original_revision_attempt_required')
            if row[3]=='running' and not resume:
                self._revision_processing_current(selector,source,binding,check,document_id,record,require_write=False)
                if lifecycle_op is not None:self._enforce_lifecycle('finance',lifecycle_op)
                return dict(state='UNKNOWN',revision=revision,attempt=row[2])
            if row[3]=='running':
                self._revision_produce(conn,selector,source,binding,check,document_id,receipt,record,(job_key,row[2]),lifecycle_op=lifecycle_op)
            elif row[3]!='complete':
                raise PermissionError('original_revision_attempt_unavailable')
            data=repo.read_completed_evidence(key,revision,job_key)
            digest=evidence_digest(data)
            self._revision_processing_current(selector,source,binding,check,document_id,record,require_write=resume)
        existing=self._revision_sources.get((selector,document_id,revision))
        if existing is None and len(self._revision_sources)>=128:raise ServiceUnavailable('enterprise_revision_sources_full')
        if existing is None:
            record['provider']=entry[4]
            record['callback']=lambda:self._original_invalidate(selector,'authority_changed')
            entry[4].add_listener(record['callback'])
            self._revision_sources[(selector,document_id,revision)]=record
        return dict(state='COMPLETE',revision=revision,attempt=row[2],digest=digest)

    def _revision_begin(self, conn, selector, source, binding, check, document, receipt, record):
        from assisthub_core.enterprise_finance.jobs import begin_processing
        key = self.finance_key(binding.customer, document)
        revision = receipt['revision']
        self._revision_processing_current(selector, source, binding, check, document, record)
        job_key = self._revision_job_key(binding, document, revision, record['material'].to_dict())
        if conn.execute('SELECT 1 FROM finance_jobs WHERE document_id=? AND revision=?', (key,revision)).fetchone():
            raise ValueError('revision_job_already_exists')
        job = begin_processing(SQLiteRepository(self.store, caller_owned=True), job_key, key, revision)
        return (job_key, job['attempt'])

    def _revision_produce(self, conn, selector, source, binding, check, document, receipt, record, job, *, lifecycle_op=None):
        import re
        from decimal import Decimal, InvalidOperation
        from copy import deepcopy
        from assisthub_core.enterprise_finance.jobs import complete_sourced_processing
        key = self.finance_key(binding.customer, document)
        revision = receipt['revision']
        repo = SQLiteRepository(self.store, caller_owned=True)
        cells = repo.read_revision(key, revision)
        self._revision_processing_current(selector, source, binding, check, document, record)
        selections = self.finance_revision_selector(deepcopy(cells))
        if type(selections) is not list or not 1 <= len(selections) <= 100:
            raise ValueError('invalid_revision_selection')
        facts = []
        for selection in selections:
            if type(selection) is not dict or set(selection) != {'id','cell','currency','unit','period'}:
                raise ValueError('invalid_revision_selection')
            if not all(_text(selection[k]) for k in ('id','currency','unit','period')):
                raise ValueError('invalid_revision_selection')
            coord = selection['cell']
            if type(coord) is not dict or set(coord) != {'page','table','row','column'} or any(type(v) is not int or v < 1 for v in coord.values()):
                raise ValueError('invalid_revision_selection')
            matches = [c for c in cells if all(c[k] == v for k, v in coord.items())]
            if len(matches) != 1:
                raise ValueError('invalid_revision_selection')
            text = matches[0]['text'].strip()
            if not re.fullmatch(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?', text):
                raise ValueError('invalid_revision_number')
            try:
                number = Decimal(text.replace(',', ''))
                if not number.is_finite(): raise ValueError('invalid_revision_number')
            except InvalidOperation as exc:
                raise ValueError('invalid_revision_number') from exc
            facts.append(dict(id=selection['id'],payload=dict(value=str(number),currency=selection['currency'],
                              unit=selection['unit'],period=selection['period']),sources=[matches[0]]))
        self._enforce_lifecycle('finance', 'revise')
        if lifecycle_op is not None:self._enforce_lifecycle('finance',lifecycle_op)
        self._revision_processing_current(selector, source, binding, check, document, record)
        complete_sourced_processing(repo, job[0], job[1], key, revision, facts)
        self._revision_processing_current(selector, source, binding, check, document, record)
        if lifecycle_op is not None:self._enforce_lifecycle('finance',lifecycle_op)
        self._enforce_lifecycle('finance', 'revise')

    def _revision_original_after_answer(self, selector, binding, payload, evidence_digest):
        revision = payload['revision']
        for citation in payload['citations']:
            document = citation['document_id']
            point = tuple(citation[k] for k in ('page','table','row','column'))
            if (selector,document,revision,point) in self._original_mappings:
                continue
            old = [r for (sel,doc,rev,loc),r in self._original_mappings.items()
                   if sel == selector and doc == document and rev != revision and loc == point and r['binding'] == binding]
            pending = self._revision_sources.get((selector,document,revision))
            if pending is not None: old.append(pending)
            if not old:
                continue
            record = old[0]
            # Multiple earlier citations may point at the same approved source;
            # never choose between competing source or approval identities.
            identity = lambda r: (r['native'],r['read'],r['processing'],r['material'],r['registry'])
            if any(identity(candidate) != identity(record) for candidate in old[1:]):
                continue
            self.register_original(selector,document_id=document,revision=revision,
                citation={k:citation[k] for k in ('page','table','row','column')},material=record['material'].to_dict(),
                read_query=record['read'],processing_query=record['processing'],registry=record['registry'],
                evidence_digest=evidence_digest)

    @staticmethod
    def _original_citation(value):
        if (type(value) is not dict or set(value) != {'page','table','row','column'} or
                any(type(value[k]) is not int or not 1 <= value[k] <= 9007199254740991 for k in value)):
            raise ContractError('invalid_original_citation')
        return tuple(value[k] for k in ('page','table','row','column'))

    @staticmethod
    def _original_identifier(value):
        return _text(value) and len(value)<=256

    @staticmethod
    def _original_token(value):
        return type(value) is str and len(value)==32 and all(c in '0123456789abcdef' for c in value)

    def _original_evidence(self, binding, check, document, revision, citation, expected_digest=None):
        from assisthub_core.enterprise_finance.answers import SQLiteRevisionReader, answer, evidence_digest
        if not callable(self.finance_key) or not check('financial_document',document,'read'):
            raise PermissionError('enterprise_authorization_denied')
        def permission(request):
            allowed = check('financial_document',request['object']['id'],request['action'])
            return dict(version='c-a/1.0',request=request,outcome='allow' if allowed else 'deny',reason=None if allowed else 'denied')
        with _transaction(self.store) as conn:
            rows=conn.execute('SELECT digest,binding_json FROM finance_answer_bindings WHERE customer=? AND principal=? AND session=? AND generation=? AND revision=?',
                (binding.customer,binding.principal,binding.session,binding.generation,revision)).fetchall()
            if expected_digest is not None:
                rows=[row for row in rows if row[0] == expected_digest]
            if len(rows)!=1: raise PermissionError('current_finance_evidence_required')
            saved=json.loads(rows[0][1])
            if saved.get('digest') != rows[0][0]: raise PermissionError('current_finance_evidence_required')
            if saved.get('document_id') != document or saved.get('revision') != revision:
                raise PermissionError('current_finance_evidence_required')
            reader=SQLiteRevisionReader(SQLiteRepository(self.store,caller_owned=True),self.finance_key)
            evidence=answer(reader,permission,customer=binding.customer,principal=binding.principal,
                            document=document,revision=revision,fact_ids=saved['fact_ids'])
            if evidence_digest(evidence)!=saved['digest']:
                raise PermissionError('current_finance_evidence_required')
            if not any(tuple(s[k] for k in ('page','table','row','column'))==citation
                       for fact in evidence['facts'] for s in fact['sources']):
                raise PermissionError('current_finance_citation_required')
            return saved['digest']

    def _original_cell_evidence(self, selector, source, binding, check, document, revision, citation):
        if not check('financial_document', document, 'read'):
            raise PermissionError('enterprise_authorization_denied')
        with _transaction(self.store) as conn:
            key = self.finance_key(binding.customer, document)
            current = conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (key,)).fetchone()
            if current is None or current[0] != revision or not self._revision_authorized(conn, selector, source, binding, check, document, revision):
                raise PermissionError('current_finance_revision_required')
            cells = SQLiteRepository(self.store, caller_owned=True).read_revision(key, revision)
            matches = [cell for cell in cells if tuple(cell[k] for k in ('page','table','row','column')) == citation]
            if len(matches) != 1 or matches[0].get('document_id') != key or matches[0].get('revision') != revision:
                raise PermissionError('current_finance_cell_required')
            return hashlib.sha256(json.dumps(matches[0], ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()

    def _original_current(self, selector, source, binding, check, record):
        a=self._native_originals.material_authority
        if source.current() is None or source.current().binding != binding or record['binding'] != binding:
            raise PermissionError('current_enterprise_source_required')
        entry=self._native_originals._entries.get(selector)
        if entry is None or entry[0] != record['native']:
            raise PermissionError('current_enterprise_source_required')
        registered=record['registry']._lookup_row(record['material'].blob_ref)
        if registered is None or registered['material']!=record['material'].to_dict():
            raise PermissionError('current_original_registry_required')
        source_grant=a._grant(record['native'])
        ticket=a.processing._ticket(record['processing']['ticket'],record['processing']['binding'])
        if (ticket is None or ticket['source_binding'] != record['native'] or
                ticket['connection'] is not source_grant['connection']):
            raise PermissionError('current_original_approval_required')
        if (a.call('check',record['read'],None) != {'allowed':True} or
                a.call('processing_release',record['processing'],None) != {'allowed':True}):
            raise PermissionError('current_original_approval_required')
        evidence = (self._original_cell_evidence(selector,source,binding,check,record['document'],record['revision'],record['citation'])
                    if record.get('evidence_kind') == 'cell' else
                    self._original_evidence(binding,check,record['document'],record['revision'],record['citation'],record['digest']))
        if evidence != record['digest']:
            raise PermissionError('current_finance_evidence_required')
        with self.store._lock:
            blob=self.store.conn.execute('SELECT media_type,bytes FROM blobs WHERE sha256=?',
                                         (record['material'].sha256.lower(),)).fetchone()
        if (blob is None or blob[0]!='application/pdf' or type(blob[1]) is not int or blob[1]<=0 or
                (record.get('size') is not None and record['size']!=blob[1])):
            raise PermissionError('current_original_adoption_required')
        return blob[1]

    def register_original(self, selector, *, document_id, revision, citation, material, read_query, processing_query, registry, evidence_digest=None):
        """Trusted host registration; never dispatched by the socket handler."""
        from adapters.capability_contracts import MaterialRef
        from adapters.multimodal.ui26_materials import DocumentRegistry
        from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
        if self._native_originals is None:
            raise ServiceUnavailable('enterprise_original_material_unconfigured')
        point=self._original_citation(citation)
        if not self._original_identifier(document_id) or not self._original_identifier(revision) or type(registry) is not DocumentRegistry:
            raise ValueError('invalid_original_registration')
        ref=MaterialRef.from_dict(material); ref.validate()
        if ref.kind!='original' or ref.mime!='application/pdf': raise ValueError('original_pdf_required')
        with self.session_context(selector) as context:
            if context is None: raise PermissionError('current_enterprise_source_required')
            source,binding=context
            a=self._native_originals.material_authority
            entry=self._native_originals._entries[selector]
            native=entry[0]
            if (type(read_query) is not dict or set(read_query)!={'ticket','binding','material','action'} or
                    read_query['binding']!=native or read_query['material']!=material or read_query['action']!='read' or
                    type(processing_query) is not dict or set(processing_query)!={'ticket','binding','action'} or
                    processing_query['action']!='release' or type(processing_query['binding']) is not dict or
                    processing_query['binding'].get('operation')!='parse_document' or
                    processing_query['binding'].get('material_ref')!=material or
                    registry.owner not in (binding.principal,json.dumps([binding.principal,native['profile']],ensure_ascii=False,sort_keys=True,separators=(',',':')))):
                raise PermissionError('original_registration_binding_mismatch')
            if registry.row(ref)['material']!=ref.to_dict(): raise PermissionError('original_registry_mismatch')
            key=(selector,document_id,revision,point)
            if key in self._original_mappings or len(self._original_mappings)>=128:
                raise ValueError('original_registration_conflict')
            document_check=CurrentPolicyProjection(source,binding,Policy,self.clock)
            check=lambda kind,key,action: (document_check('enterprise_finance','original_open','execute') and document_check(kind,key,action))
            if not check('enterprise','context','read'):
                raise PermissionError('current_finance_operation_denied')
            record={'binding':binding,'native':dict(native),'read':json.loads(json.dumps(read_query)),
                    'processing':json.loads(json.dumps(processing_query)), 'document':document_id,
                    'revision':revision,'citation':point,'material':ref,'registry':registry}
            record['digest']=self._original_evidence(binding,check,document_id,revision,point,evidence_digest)
            record['size']=self._original_current(selector,source,binding,check,record)
            def changed(): self._original_invalidate(selector,'authority_changed')
            record['provider']=entry[4]; record['callback']=changed
            entry[4].add_listener(changed)
            self._original_mappings[key]=record

    def _original_drop(self, token):
        row=self._original_handles.pop(token,None)
        if row is not None:
            row['timer'].cancel()
            row['context'].__exit__(None,None,None)

    def _original_invalidate(self, selector, reason):
        if self._native_originals is None: return
        a=self._native_originals.material_authority
        with a.lock:
            for token,row in list(self._original_handles.items()):
                if selector is None or row['selector']==selector:self._original_drop(token)
            for key,row in list(self._revision_sources.items()):
                if selector is None or key[0]==selector:
                    self._revision_sources.pop(key)
                    row['provider'].remove_listener(row['callback'])
            for key,row in list(self._original_mappings.items()):
                if selector is None or key[0]==selector:
                    self._original_mappings.pop(key)
                    row['provider'].remove_listener(row['callback'])

    @staticmethod
    def _original_fingerprint(info):
        return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)

    def _original_call(self, selector, source, binding, check, op, args):
        from adapters.multimodal.intake import _open_controlled, _IntakeError
        if self._native_originals is None: raise ServiceUnavailable('enterprise_original_material_unconfigured')
        if type(args) is not dict: raise ContractError('invalid_original_arguments')
        a=self._native_originals.material_authority
        if op=='original_open':
            cell_mode = set(args) == {'document_id','revision','citation','evidence_kind'} and args['evidence_kind'] == 'cell'
            if not cell_mode: _fields(args,('document_id','revision','citation'))
            point=self._original_citation(args['citation'])
            if not self._original_identifier(args['document_id']) or not self._original_identifier(args['revision']):raise ContractError('invalid_original_arguments')
            if cell_mode:
                record=self._revision_sources.get((selector,args['document_id'],args['revision']))
                if record is not None:
                    record=dict(record,revision=args['revision'],citation=point,evidence_kind='cell')
                    record['digest']=self._original_cell_evidence(selector,source,binding,check,args['document_id'],args['revision'],point)
            else:
                record=self._original_mappings.get((selector,args['document_id'],args['revision'],point))
            if record is None: raise ServiceUnavailable('enterprise_original_material_unconfigured')
            if len(self._original_handles)>=128: raise ServiceUnavailable('enterprise_original_handles_full')
            try:
                size = self._original_current(selector,source,binding,check,record)
                if cell_mode: record['size'] = size
                query=record['processing']; ticket=a.processing._ticket(query['ticket'],query['binding'])
                if ticket is None:raise PermissionError('current_original_approval_required')
                current=source.current()
                if current is None or current.binding!=binding:
                    raise PermissionError('current_enterprise_source_required')
                started=time.monotonic(); now=self.clock()
                matching=[g for g in current.authority.grants if
                    (g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action)==
                    (binding.customer,binding.principal,current.role,'financial_document',record['document'],'read')]
                if any(g.revoked for g in matching):
                    raise PermissionError('enterprise_authorization_denied')
                utc_now=now.astimezone(timezone.utc)
                live=[(g.expires_at.astimezone(timezone.utc)-utc_now).total_seconds() for g in matching
                      if not g.revoked and g.expires_at.astimezone(timezone.utc)>utc_now]
                if not live:raise PermissionError('enterprise_authorization_denied')
                deadline=min(started+300.0,ticket['deadline'],
                             started+ticket['expires_at']-a.verifier.clock(),started+max(live))
                if deadline-time.monotonic()<1:raise PermissionError('current_original_approval_required')
                ref=record['material']; registry=record['registry']
                path=registry.resolve(ref)
                cm=_open_controlled(path,registry.root)
                stream,directory,filename=cm.__enter__()
                try:
                    before=os.fstat(stream.fileno())
                    if before.st_size!=record['size'] or before.st_size>100*1024*1024:raise PermissionError('original_size_invalid')
                    digest=hashlib.sha256(); head=b''
                    while True:
                        chunk=stream.read(262144)
                        if not chunk:break
                        if not head:head=chunk[:5]
                        digest.update(chunk)
                    after=os.fstat(stream.fileno()); path_info=os.stat(filename,dir_fd=directory,follow_symlinks=False)
                    fingerprint=self._original_fingerprint(after)
                    if (head!=b'%PDF-' or digest.hexdigest()!=ref.sha256.lower() or
                            self._original_fingerprint(before)!=fingerprint or self._original_fingerprint(path_info)!=fingerprint):
                        raise PermissionError('original_integrity_failed')
                    self._original_current(selector,source,binding,check,record)
                    remaining=deadline-time.monotonic()
                    if remaining < 1:raise PermissionError('current_original_approval_required')
                    token=uuid.uuid4().hex
                    def expire():
                        with a.lock:self._original_drop(token)
                    timer=threading.Timer(max(0,deadline-time.monotonic()),expire);timer.daemon=True
                    self._original_handles[token]={'selector':selector,'record':record,'context':cm,'stream':stream,
                        'directory':directory,'filename':filename,'fingerprint':fingerprint,'timer':timer,
                        'deadline':deadline}
                    try:timer.start()
                    except BaseException:
                        self._original_handles.pop(token,None)
                        raise
                    remaining=deadline-time.monotonic()
                    if remaining < 1:
                        self._original_handles.pop(token,None)
                        timer.cancel()
                        raise PermissionError('current_original_approval_required')
                    return _result('c-f/1.0',dict(handle=token,document_id=args['document_id'],revision=args['revision'],
                        locator={'kind':'page','page':point[0]},mime='application/pdf',size=before.st_size,
                        sha256=ref.sha256.lower(),expires_in_s=int(remaining)))
                except BaseException:
                    cm.__exit__(None,None,None);raise
            except PermissionError as exc:raise ServiceRejected(str(exc)) from exc
            except (OSError,ValueError,KeyError,TypeError,_IntakeError) as exc:raise ServiceUnavailable('enterprise_original_unavailable') from exc
        if op=='original_read':
            _fields(args,('handle','offset','length'))
            if (not self._original_token(args['handle']) or type(args['offset']) is not int or not 0<=args['offset']<=9007199254740991 or
                    type(args['length']) is not int or not 1<=args['length']<=262144):
                raise ContractError('invalid_original_range')
        else:
            _fields(args,('handle',))
            if not self._original_token(args['handle']):raise ContractError('invalid_original_handle')
        token=args['handle']; row=self._original_handles.get(token)
        if row is None or row['selector']!=selector or row['record']['binding']!=binding:
            raise ServiceRejected('current_original_handle_required')
        try:
            if time.monotonic()>=row['deadline']:raise PermissionError('original_handle_expired')
            self._original_current(selector,source,binding,check,row['record'])
            if op=='original_release':
                self._original_drop(token)
                return _result('c-f/1.0',{'released':True})
            size=row['fingerprint'][2]
            if args['offset']>size:raise ValueError('invalid_original_range')
            def valid_file():
                return (self._original_fingerprint(os.fstat(row['stream'].fileno()))==row['fingerprint'] and
                        self._original_fingerprint(os.stat(row['filename'],dir_fd=row['directory'],follow_symlinks=False))==row['fingerprint'])
            if not valid_file():raise PermissionError('original_integrity_failed')
            data=os.pread(row['stream'].fileno(),args['length'],args['offset'])
            if len(data)!=min(args['length'],size-args['offset']):
                raise PermissionError('original_read_incomplete')
            if not valid_file():raise PermissionError('original_integrity_failed')
            encoded=base64.b64encode(data).decode('ascii')
            self._original_current(selector,source,binding,check,row['record'])
            if time.monotonic()>=row['deadline']:raise PermissionError('original_handle_expired')
            return _result('c-f/1.0',dict(handle=token,offset=args['offset'],data_base64=encoded,
                                         total_bytes=size,eof=args['offset']+len(data)>=size))
        except (PermissionError,OSError,ValueError,KeyError,TypeError) as exc:
            self._original_drop(token)
            raise ServiceRejected('current_original_authority_required') from exc

    def _finance_question(self, conn, selector, source, binding, check, op, args, *, answer_binding=None):
        from assisthub_core.enterprise_finance.answers import SQLiteRevisionReader, AnswerProvider, answer, evidence_digest
        from assisthub_core.enterprise_finance.exports import ExportProvider, export
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if (not {'finance_jobs', 'finance_documents', 'finance_revisions'} <= tables or not _finance_storage_ready(conn)
                or not all(callable(x) for x in (self.finance_key, self.finance_selector, self.finance_answerer))):
            raise ServiceUnavailable('enterprise_finance_question_unconfigured')
        scope = (binding.customer, binding.principal, binding.session, binding.generation)
        reader = SQLiteRevisionReader(SQLiteRepository(self.store, caller_owned=True), self.finance_key)
        def permission(request):
            obj = request['object']['id']
            allowed = (check('financial_document', obj, request['action']) and
                       self._revision_authorized(conn,selector,source,binding,check,obj,args['revision']))
            return dict(version='c-a/1.0', request=request, outcome='allow' if allowed else 'deny',
                        reason=None if allowed else 'denied')
        saved = []
        def save(c, p, item):
            saved.append(item)
            encoded = json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            conn.execute('INSERT OR IGNORE INTO finance_answer_bindings VALUES (?,?,?,?,?,?,?)',
                         (*scope, item['revision'], item['digest'], encoded))
        def load(c, p, revision):
            rows = conn.execute('SELECT binding_json FROM finance_answer_bindings WHERE customer=? AND principal=? AND session=? AND generation=? AND revision=?', (*scope, revision)).fetchall()
            if len(rows) != 1:
                raise ValueError('missing_or_ambiguous_answer_binding')
            return json.loads(rows[0][0])
        def persist(c, p, request, payload):
            item = load(c, p, request['revision'])
            fingerprint = hashlib.sha256(json.dumps([request, item], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            digest = hashlib.sha256(payload).hexdigest()
            row = conn.execute('SELECT fingerprint, revision, export_id, payload, digest FROM finance_export_receipts WHERE customer=? AND principal=? AND session=? AND generation=? AND request_key=?', (*scope, request['idempotencyKey'])).fetchone()
            if row is not None:
                if row[0] != fingerprint or row[1] != request['revision'] or bytes(row[3]) != payload or row[4] != digest:
                    raise ValueError('export_idempotency_conflict')
                return dict(revision=row[1], export_id=row[2])
            export_id = uuid.uuid4().hex
            conn.execute('INSERT INTO finance_export_receipts VALUES (?,?,?,?,?,?,?,?,?,?)', (*scope, request['idempotencyKey'], fingerprint, request['revision'], export_id, payload, digest))
            return dict(revision=request['revision'], export_id=export_id)
        customer, principal = binding.customer, binding.principal
        if op == 'answer':
            selection = AnswerProvider(reader, permission, self.finance_selector, self.finance_answerer, save)(customer, principal, args)
            document = selection['document_id']
            evidence = answer(reader, permission, customer=customer, principal=principal, document=document,
                              revision=args['revision'], fact_ids=selection['fact_ids'])
            if len(saved) != 1 or evidence_digest(evidence) != saved[0]['digest']:
                raise ValueError('answer_evidence_changed')
            if answer_binding is not None:
                answer_binding.update(saved[0])
            result = dict(revision=args['revision'], answer=selection['answer'],
                          citations=[source for fact in evidence['facts'] for source in fact['sources']])
            action = 'read'
        else:
            provider = ExportProvider(reader, permission, load, persist)
            selected = provider('resolve', customer, principal, args)
            document = selected['document_id']
            payload = export(reader, permission, customer=customer, principal=principal, document=document,
                             revision=args['revision'], fact_ids=selected['fact_ids'])
            result = provider('commit', customer, principal, args, payload)
            action = 'export'
        self._enforce_lifecycle('finance', op)
        if not check('financial_document', document, action) or (op == 'export' and not check('financial_document', document, 'read')):
            raise PermissionError('authorization not granted')
        self._enforce_lifecycle('finance', op)
        return _result('c-f/1.0', result)

    def _finance(self, conn, selector, source, binding, check, op, document, args):
        customer = binding.customer
        if self.finance_key is None:
            raise ServiceUnavailable('enterprise_finance_key_unconfigured')
        key = self.finance_key(customer, document)
        if not _text(key):
            raise ServiceUnavailable('enterprise_finance_key_unavailable')
        repo = SQLiteRepository(self.store, caller_owned=True)
        if op in ('answer', 'export'):
            _fields(args, ('document_id', 'revision', 'fact_ids'))
            from assisthub_core.enterprise_finance.answers import SQLiteRevisionReader, answer
            from assisthub_core.enterprise_finance.exports import export
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='finance_jobs'").fetchone() is None:
                raise ServiceUnavailable('enterprise_finance_evidence_unconfigured')
            def permission(request):
                allowed = (check('financial_document', document, request['action']) and
                           self._revision_authorized(conn,selector,source,binding,check,document,args['revision']))
                return dict(version='c-a/1.0', request=request, outcome='allow' if allowed else 'deny',
                            reason=None if allowed else 'denied')
            reader = SQLiteRevisionReader(repo, self.finance_key)
            payload = (answer if op == 'answer' else export)(reader, permission, customer=customer,
                principal=binding.principal, document=document, revision=args['revision'], fact_ids=args['fact_ids'])
            if op == 'export':
                payload = payload.decode('utf-8')
            return _result('c-f/1.0', payload)
        if op == 'get_revision':
            _fields(args, ('document_id', 'revision'))
            if not _text(args['revision']):
                raise ContractError('invalid_revision')
            cells = repo.read_revision(key, args['revision'])
            cells = [dict(cell, document_id=document) for cell in cells]
            return _result('c-f/1.0', dict(document_id=document, revision=args['revision'], cells=cells))
        if set(args) == {'document_id', 'revision', 'cell', 'text', 'request_key'}:
            # F03-D edit replay needs both F02-J validation and its registered
            # receipt migration. Do not claim a successful edit without either.
            try:
                from assisthub_core.enterprise_finance.jobs import edit_cell
            except ImportError as exc:
                raise ServiceUnavailable('enterprise_finance_edit_producer_unconfigured') from exc
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='finance_edit_receipts'").fetchone() is None:
                raise ServiceUnavailable('enterprise_finance_edit_migration_unavailable')
            if (not _text(args['request_key']) or not isinstance(args['cell'], dict)
                    or args['cell'].get('document_id') != document):
                raise ContractError('invalid_cell_identity')
            request = dict(args, document_id=key,
                           request_key=json.dumps([customer, args['request_key']], ensure_ascii=False, separators=(',', ':')),
                           cell=dict(args['cell'], document_id=key))
            receipt = edit_cell(repo, request)
            return _result('c-f/1.0', dict(receipt, document_id=document, request_key=args['request_key']))
        _fields(args, ('document_id', 'expected', 'revision', 'cells'))
        if not isinstance(args['cells'], list):
            raise ContractError('invalid_cells')
        if any(not isinstance(c, dict) or c.get('document_id') != document for c in args['cells']):
            raise ContractError('invalid_cell_identity')
        cells = [dict(c, document_id=key) for c in args['cells']]
        save_revision(repo, key, args['expected'], args['revision'], cells)
        return _result('c-f/1.0', dict(document_id=document, revision=args['revision'], cells=args['cells']))

    def _minutes_service(self, conn, customer, check):
        from assisthub_core.enterprise_meetings.minutes import MinutesService
        from assisthub_core.enterprise_meetings.minutes_repository import SQLiteMinutesRepository
        def authority(request):
            return (request.get('domain_id') == customer and
                    check('transcript', request.get('transcript_id'),
                          'write' if request.get('action') == 'generate_minutes' else 'read'))
        return MinutesService(SQLiteTranscriptRepository(conn, customer),
                              SQLiteMinutesRepository(conn), authority, self.minutes_generator)

    def _confirmation(self, binding, check, op, args):
        from assisthub_core.enterprise_meetings.actions import ConfirmationService, minutes_resolver
        with self.store._lock:
            tables = {row[0] for row in self.store.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
        required = {'meeting_action_intents'}
        if op == 'confirm_action':
            required |= {'enterprise_minutes', 'enterprise_transcript_revisions', 'tasks', 'task_events'}
        if not required <= tables:
            raise ServiceUnavailable('enterprise_action_unconfigured:' + op)
        if not check('enterprise', 'context', 'read'):
            raise ServiceRejected('enterprise_authorization_denied')
        def authorize(identity, intent, operation):
            allowed = (identity == binding and intent.get('tenant') == binding.customer and
                       check('meeting_action', intent.get('proposal'),
                             'write' if op == 'confirm_action' else 'read'))
            self._enforce_lifecycle('meetings', op)
            return allowed
        service = ConfirmationService(
            self.store, lambda identity: identity.customer,
            minutes_resolver(lambda conn, identity: self._minutes_service(conn, identity.customer, check),
                             lambda identity: identity.customer), authorize, self.clock)
        try:
            if op == 'confirm_action':
                payload = service.confirm(binding, args)
            elif op == 'receipt_by_key':
                _fields(args, ('idempotency_key',))
                payload = service.receipt_by_key(binding, args['idempotency_key'])
            else:
                _fields(args, ('receipt_id',))
                payload = service.receipt(binding, args['receipt_id'])
            # Confirmation checks lifecycle inside its Core transaction; a
            # post-commit failure would misreport an already-created task.
            if op != 'confirm_action':
                if not check('enterprise', 'context', 'read'):
                    raise ServiceRejected('enterprise_authorization_denied')
                self._enforce_lifecycle('meetings', op)
            return _result('c-m/1.0', payload)
        except PermissionError as exc:
            raise ServiceRejected('enterprise_authorization_denied') from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise ContractError('invalid_or_stale_enterprise_revision') from exc

    def _meeting(self, conn, customer, check, op, transcript_id, args):
        repo = SQLiteTranscriptRepository(conn, customer)
        if op == 'get_minutes':
            _fields(args, ('transcript_id', 'revision'))
            if self.minutes_generator is None or conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='enterprise_minutes'").fetchone() is None:
                raise ServiceUnavailable('enterprise_minutes_unconfigured')
            payload = self._minutes_service(conn, customer, check).generate(args)
            return _result('c-m/1.0', payload)
        if op == 'load_transcript':
            _fields(args, ('transcript_id',))
            history = repo.history(transcript_id)
            if not history:
                raise ServiceUnavailable('enterprise_transcript_not_found')
            return _result('c-m/1.0', revision_payload(history[-1]))
        _fields(args, ('transcript_id', 'expected_revision', 'segments'))
        if not isinstance(args['segments'], list):
            raise ContractError('invalid_segments')
        segments = tuple(Segment(**segment) for segment in args['segments'])
        return save_revision_result(repo, transcript_id, args['expected_revision'], segments, version='c-m/1.0')


def bind_enterprise(host, session_context, **options):
    return EnterpriseService(host.store, session_context, **options).bind(host)
