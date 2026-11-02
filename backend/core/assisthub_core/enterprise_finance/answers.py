"""Bounded, deterministic evidence answers over an injected repository.

Fixture port: repository.read_revision(customer, document, revision) returns a
mapping with document_id, revision and facts. Each fact has id, payload and
sources; payload and source cells use the I-D C-F fragment shapes. The
permission callable accepts a C-A request and returns its bound response.
Neither port provides production authorization fencing. For natural questions,
the host must supply a configurable selector/answerer that maps a question and
authorized evidence to selected fact IDs and a response, handles missing or
ambiguous evidence, and preserves citations. The bounded fact-ID operation is
an evidence primitive, not a fixed-question evaluation gate or an answerer.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import hashlib
import json

MAX_FACTS = 100
MAX_SOURCES = 20
MAX_TEXT = 4096


class EvidenceError(ValueError):
    pass


class ConfigurationError(RuntimeError):
    """A required trusted host capability has not been configured."""


def evidence_digest(result):
    return hashlib.sha256(json.dumps(result, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


class SQLiteRevisionReader:
    """Adapt F02-J's caller-owned reader to the provisional answer port.

    resolve_key must bind the customer and document to the repository key; the
    finance schema itself does not provide tenant isolation. The caller owns
    the Core writer lock and an active transaction for the entire operation.
    job_key selects a completed job, or None requires an unambiguous result.
    Associations are caller supplied and unverified, not extracted truth.
    """
    def __init__(self, repository, resolve_key, job_key=None):
        if not getattr(repository, 'caller_owned', False) or not callable(resolve_key):
            raise ValueError('caller-owned repository and key resolver required')
        if job_key is not None and not _text(job_key):
            raise ValueError('invalid job key')
        self.repository = repository
        self.resolve_key = resolve_key
        self.job_key = job_key

    def read_revision(self, customer, document, revision):
        key = self.resolve_key(customer, document)
        if not _text(key):
            raise EvidenceError('document binding unavailable')
        data = self.repository.read_completed_evidence(key, revision, self.job_key)
        data['document_id'] = document
        for fact in data['facts']:
            for source in fact['sources']:
                source['document_id'] = document
        return data


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip() and len(value) <= MAX_TEXT


def _authorize(permission, customer, principal, document, action):
    request = {'version': 'c-a/1.0', 'customer': {'id': customer},
               'principal': {'id': principal}, 'object': {'kind': 'financial_document', 'id': document},
               'action': action}
    response = permission(deepcopy(request))
    if (not isinstance(response, dict) or set(response) != {'version', 'request', 'outcome', 'reason'}
            or response['version'] != 'c-a/1.0' or response['request'] != request
            or response['outcome'] != 'allow' or response['reason'] is not None):
        raise PermissionError('authorization not granted')


def _snapshot(repository, customer, document, revision):
    data = deepcopy(repository.read_revision(customer, document, revision))
    if not isinstance(data, dict) or set(data) != {'document_id', 'revision', 'facts'} or data['document_id'] != document or data['revision'] != revision:
        raise EvidenceError('revision mismatch')
    facts = data['facts']
    if not isinstance(facts, list) or len(facts) > MAX_FACTS:
        raise EvidenceError('fact limit or shape')
    seen = set()
    for fact in facts:
        if not isinstance(fact, dict) or set(fact) != {'id', 'payload', 'sources'} or not _text(fact['id']) or fact['id'] in seen:
            raise EvidenceError('invalid fact identity')
        seen.add(fact['id'])
        p = fact['payload']
        if not isinstance(p, dict) or set(p) != {'value', 'currency', 'unit', 'period'} or not all(_text(p[k]) for k in ('currency', 'unit', 'period')):
            raise EvidenceError('invalid fact')
        if p['value'] is not None:
            try:
                if not _text(p['value']) or not Decimal(p['value']).is_finite():
                    raise EvidenceError('invalid value')
            except InvalidOperation as exc:
                raise EvidenceError('invalid value') from exc
        sources = fact['sources']
        if not isinstance(sources, list) or not sources or len(sources) > MAX_SOURCES:
            raise EvidenceError('invalid sources')
        for s in sources:
            if not isinstance(s, dict) or set(s) != {'document_id', 'revision', 'page', 'table', 'row', 'column', 'text', 'verification_status'} or s['document_id'] != document or s['revision'] != revision or s['verification_status'] != 'unverified' or not isinstance(s['text'], str) or len(s['text']) > MAX_TEXT or any(type(s[k]) is not int or s[k] < 1 for k in ('page', 'table', 'row', 'column')):
                raise EvidenceError('invalid source')
    return data


def answer(repository, permission, *, customer, principal, document, revision, fact_ids):
    """Return bounded selected facts; natural-question selection is a separate caller contract."""
    if not all(_text(x) for x in (customer, principal, document, revision)) or not isinstance(fact_ids, (list, tuple)) or not fact_ids or len(fact_ids) > MAX_FACTS or any(not _text(x) for x in fact_ids) or len(set(fact_ids)) != len(fact_ids):
        raise EvidenceError('invalid request')
    _authorize(permission, customer, principal, document, 'read')
    snapshot = _snapshot(repository, customer, document, revision)
    index = {f['id']: f for f in snapshot['facts']}
    if any(i not in index for i in fact_ids):
        raise EvidenceError('unknown fact')
    result = {'document_id': document, 'revision': revision, 'facts': [index[i] for i in fact_ids]}
    _authorize(permission, customer, principal, document, 'read')
    return result


class AnswerProvider:
    """I-B answer_provider(customer, principal, args), constructed per fenced context.

    selector(customer, principal, question, revision) returns exactly document_id
    and fact_ids. answerer(question, evidence) returns bounded nonempty text.
    save_binding(customer, principal, binding) must durably bind the latest
    answer for that identity and revision within the host's transaction. It
    must reject ambiguous bindings rather than guess. The host must roll back
    all callback effects when the enclosing I-B operation fails.
    """
    def __init__(self, reader, permission, selector, answerer, save_binding):
        if not all(callable(x) for x in (permission, selector, answerer, save_binding)):
            raise ConfigurationError('permission, selector, answerer and binding store required')
        if not isinstance(reader, SQLiteRevisionReader):
            raise ConfigurationError('SQLiteRevisionReader required')
        self.reader, self.permission = reader, permission
        self.selector, self.answerer, self.save_binding = selector, answerer, save_binding

    def __call__(self, customer, principal, args):
        if (not isinstance(args, dict) or set(args) != {'question', 'revision'}
                or not all(_text(x) for x in (customer, principal, args['question'], args['revision']))):
            raise EvidenceError('invalid question request')
        question, revision = args['question'], args['revision']
        selected = self.selector(customer, principal, question, revision)
        if not isinstance(selected, dict) or set(selected) != {'document_id', 'fact_ids'}:
            raise EvidenceError('invalid question selection')
        document, fact_ids = selected['document_id'], selected['fact_ids']
        evidence = answer(self.reader, self.permission, customer=customer, principal=principal,
                          document=document, revision=revision, fact_ids=fact_ids)
        response = self.answerer(question, deepcopy(evidence))
        if not _text(response):
            raise EvidenceError('invalid answer text')
        current = answer(self.reader, self.permission, customer=customer, principal=principal,
                         document=document, revision=revision, fact_ids=fact_ids)
        if evidence_digest(current) != evidence_digest(evidence):
            raise EvidenceError('answer evidence changed')
        binding = dict(document_id=document, revision=revision,
                       fact_ids=[f['id'] for f in evidence['facts']], digest=evidence_digest(evidence))
        self.save_binding(customer, principal, deepcopy(binding))
        return dict(document_id=document, fact_ids=binding['fact_ids'], answer=response)
