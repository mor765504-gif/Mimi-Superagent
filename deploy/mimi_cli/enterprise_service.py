"""Host-only enterprise adapters over Core's existing writer.

The trusted session context must fence its binding, policy and effect for the
whole context lifetime. This module does not authenticate a selector or create
that fence. Its caller supplies those host capabilities explicitly.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json

from assisthub_core.contracts import ContractError
from assisthub_core.service_host import ServiceRejected, ServiceUnavailable
from assisthub_core.enterprise_auth.policy import Policy
from assisthub_core.enterprise_finance.jobs import save_revision
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.enterprise_meetings.transcript import Segment, revision_payload, save_revision_result
from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository

FINANCE = frozenset(('list_materials', 'get_revision', 'revise', 'answer', 'export'))
MEETINGS = frozenset(('load_transcript', 'save_transcript', 'get_minutes', 'confirm_action'))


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
                 clock=None):
        if not callable(session_context):
            raise ValueError('trusted_session_context_required')
        if material_listing is not None and not callable(material_listing):
            raise ValueError('invalid_material_listing')
        if finance_key is not None and not callable(finance_key):
            raise ValueError('invalid_finance_key_resolver')
        self.store, self.session_context = store, session_context
        self.material_listing, self.finance_key = material_listing, finance_key
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def bind(self, host):
        if host.store is not self.store:
            raise ValueError('enterprise_requires_core_store')
        if any(domain in host.enterprise_hosts for domain in ('enterprise_finance', 'enterprise_meetings', 'enterprise_access')):
            raise ValueError('duplicate_enterprise_host_binding')
        host.bind_enterprise('enterprise_finance', lambda r: self.call('finance', r))
        host.bind_enterprise('enterprise_meetings', lambda r: self.call('meetings', r))
        host.bind_enterprise('enterprise_access', self.read_context)
        return self

    def read_context(self, request):
        _fields(request, ('selector', 'operation', 'args'))
        if not _text(request['selector']) or request['operation'] != 'read_context':
            raise ContractError('invalid_enterprise_request')
        _fields(request['args'], ())
        with self.session_context(request['selector']) as context:
            if context is None:
                raise ServiceRejected('enterprise_session_unavailable')
            source, binding = context
            from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
            check = CurrentPolicyProjection(source, binding, Policy, self.clock)
            if not check('enterprise', 'context', 'read'):
                raise ServiceRejected('enterprise_authorization_denied')
            # The frozen schema has no per-action state. Until every exposed
            # action is wired, claiming a whole domain available is misleading.
            capabilities = dict(finance='unconfigured', meetings='unconfigured',
                                browser='unconfigured')
            if not check('enterprise', 'context', 'read'):
                raise ServiceRejected('enterprise_authorization_denied')
            return dict(version='enterprise-context/1', session_id=binding.session,
                        customer_id=binding.customer, principal_id=binding.principal,
                        capabilities=capabilities)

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
            if op in ('answer', 'export', 'get_minutes', 'confirm_action'):
                raise ServiceUnavailable('enterprise_action_unconfigured:' + op)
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
                return _result('c-f/1.0', visible)
            id_field = 'document_id' if domain == 'finance' else 'transcript_id'
            obj = args.get(id_field)
            if not _text(obj):
                raise ContractError('invalid_enterprise_object')
            kind = 'financial_document' if domain == 'finance' else 'transcript'
            action = 'write' if op in ('revise', 'save_transcript') else 'read'
            if not check(kind, obj, action):
                raise ServiceRejected('enterprise_authorization_denied')
            try:
                with _transaction(self.store) as conn:
                    if domain == 'finance':
                        result = self._finance(conn, binding.customer, op, obj, args)
                    else:
                        result = self._meeting(conn, binding.customer, op, obj, args)
                    if not check(kind, obj, action):
                        raise ServiceRejected('enterprise_authorization_denied')
                    return result
            except (ValueError, KeyError, TypeError) as exc:
                raise ContractError('invalid_or_stale_enterprise_revision') from exc

    def _finance(self, conn, customer, op, document, args):
        if self.finance_key is None:
            raise ServiceUnavailable('enterprise_finance_key_unconfigured')
        key = self.finance_key(customer, document)
        if not _text(key):
            raise ServiceUnavailable('enterprise_finance_key_unavailable')
        repo = SQLiteRepository(self.store, caller_owned=True)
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

    def _meeting(self, conn, customer, op, transcript_id, args):
        repo = SQLiteTranscriptRepository(conn, customer)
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
