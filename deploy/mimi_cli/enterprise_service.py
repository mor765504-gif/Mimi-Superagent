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
import hashlib
import json
import uuid

from assisthub_core.contracts import ContractError
from assisthub_core.service_host import ServiceRejected, ServiceUnavailable
from assisthub_core.enterprise_auth.policy import Policy
from assisthub_core.enterprise_finance.jobs import save_revision
from assisthub_core.enterprise_finance.repository import SQLiteRepository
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

FINANCE = frozenset(('download', 'list_materials', 'get_revision', 'revise', 'answer', 'export'))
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
                 finance_selector=None, finance_answerer=None):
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
        self.finance_selector, self.finance_answerer = finance_selector, finance_answerer
        self.store, self.session_context = store, session_context
        self.material_listing, self.finance_key = material_listing, finance_key
        self.lifecycle_status = lifecycle_status
        self.minutes_generator = minutes_generator
        self.host = None
        self.handlers = {}
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def bind(self, host):
        if host.store is not self.store:
            raise ValueError('enterprise_requires_core_store')
        if any(domain in host.enterprise_hosts for domain in ('enterprise_finance', 'enterprise_meetings', 'enterprise_access')):
            raise ValueError('duplicate_enterprise_host_binding')
        self.handlers = {'finance': lambda r: self.call('finance', r),
                         'meetings': lambda r: self.call('meetings', r)}
        host.bind_enterprise('enterprise_finance', self.handlers['finance'])
        host.bind_enterprise('enterprise_meetings', self.handlers['meetings'])
        host.bind_enterprise('enterprise_access', self.read_context)
        self.host = host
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

    def _operations(self):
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
            'list_materials': bound['finance'] and callable(self.material_listing),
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
        result = {}
        for operation, available in configured.items():
            domain = 'finance' if operation in FINANCE or operation == 'revise_cell' else 'meetings'
            lifecycle_op = 'revise' if operation == 'revise_cell' else operation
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
            operations = self._operations()
            capabilities = dict(finance=self._capability(operations, ('list_materials', 'get_revision', 'revise')),
                                meetings=self._capability(operations, ('load_transcript', 'save_transcript')),
                                browser='unconfigured')
            if not check('enterprise', 'context', 'read'):
                raise ServiceRejected('enterprise_authorization_denied')
            return dict(version='enterprise-context/1', session_id=binding.session,
                        customer_id=binding.customer, principal_id=binding.principal,
                        generation=binding.generation, capabilities=capabilities, operations=operations)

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
        _fields(request, ('selector', 'operation', 'args'))
        selector, op, args = request['selector'], request['operation'], request['args']
        if not _text(selector) or not isinstance(args, dict) or not isinstance(op, str) or op not in (FINANCE if domain == 'finance' else MEETINGS):
            raise ContractError('invalid_enterprise_request')
        # A context is created only by trusted host configuration, never JSON.
        with self.session_context(selector) as context:
            if context is None:
                raise ServiceRejected('enterprise_session_unavailable')
            source, binding = context
            try:
                from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
            except ImportError as exc:
                raise ServiceUnavailable('enterprise_policy_projection_unconfigured') from exc
            check = CurrentPolicyProjection(source, binding, Policy, self.clock)
            self._enforce_lifecycle(domain, op)
            if op in ('confirm_action', 'receipt', 'receipt_by_key'):
                return self._confirmation(binding, check, op, args)
            if op == 'list_materials':
                _fields(args, ())
                if self.material_listing is None:
                    raise ServiceUnavailable('enterprise_material_listing_unconfigured')
                items = self.material_listing(binding.customer)
                if not isinstance(items, list):
                    raise ServiceUnavailable('enterprise_material_listing_invalid')
                visible = []
                for item in items:
                    if (not isinstance(item, dict) or set(item) != {'document_id', 'title', 'revision'}
                            or not all(_text(item[k]) for k in item)):
                        raise ServiceUnavailable('enterprise_material_listing_invalid')
                    if check('financial_document', item['document_id'], 'read'):
                        visible.append(dict(item))
                self._enforce_lifecycle(domain, op)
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
                            allowed=check('financial_document',request['object']['id'],request['action'])
                            return dict(version='c-a/1.0',request=request,outcome='allow' if allowed else 'deny',reason=None if allowed else 'denied')
                        reader=SQLiteRevisionReader(SQLiteRepository(self.store,caller_owned=True),self.finance_key)
                        current=export(reader,permission,customer=binding.customer,principal=binding.principal,document=document,revision=revision,fact_ids=saved['fact_ids'])
                        if bytes(raw)!=current or hashlib.sha256(current).hexdigest()!=digest: raise ValueError('export_evidence_changed')
                        self._enforce_lifecycle('finance',op)
                        if not check('financial_document',document,'read') or not check('financial_document',document,'export'): raise PermissionError('denied')
                        return _result('c-f/1.0',dict(export_id=args['export_id'],revision=revision,data=base64.b64encode(current).decode('ascii'),sha256=digest))
                except PermissionError as exc: raise ServiceRejected('enterprise_authorization_denied') from exc
                except (ValueError,KeyError,TypeError) as exc: raise ContractError('invalid_export') from exc
            if domain == 'finance' and op in ('answer', 'export') and 'document_id' not in args:
                try:
                    with _transaction(self.store) as conn:
                        result = self._finance_question(conn, binding, check, op, args)
                        self._enforce_lifecycle(domain, op)
                        return result
                except PermissionError as exc:
                    raise ServiceRejected('enterprise_authorization_denied') from exc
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
                with _transaction(self.store) as conn:
                    if domain == 'finance':
                        result = self._finance(conn, binding, check, op, obj, args)
                    else:
                        result = self._meeting(conn, binding.customer, check, op, obj, args)
                    self._enforce_lifecycle(domain, op)
                    if not check(kind, obj, action):
                        raise ServiceRejected('enterprise_authorization_denied')
                    self._enforce_lifecycle(domain, op)
                    return result
            except PermissionError as exc:
                raise ServiceRejected('enterprise_authorization_denied') from exc
            except (ValueError, KeyError, TypeError) as exc:
                raise ContractError('invalid_or_stale_enterprise_revision') from exc

    def _finance_question(self, conn, binding, check, op, args):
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
            allowed = check('financial_document', obj, request['action'])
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

    def _finance(self, conn, binding, check, op, document, args):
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
                allowed = check('financial_document', document, request['action'])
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
