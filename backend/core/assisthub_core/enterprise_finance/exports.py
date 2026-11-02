"""Deterministic export from a freshly authorized fixed revision."""
import json
from copy import deepcopy
from .answers import (answer, _authorize, _text, evidence_digest, EvidenceError,
                      ConfigurationError, SQLiteRevisionReader)


def export(repository, permission, *, customer, principal, document, revision, fact_ids):
    _authorize(permission, customer, principal, document, 'export')
    result = answer(repository, permission, customer=customer, principal=principal,
                    document=document, revision=revision, fact_ids=fact_ids)
    payload = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    _authorize(permission, customer, principal, document, 'export')
    return payload


class ExportProvider:
    """I-B export_provider, constructed once per fenced export operation.

    load_binding(customer, principal, revision) returns the exact binding saved
    by AnswerProvider, or raises on missing/ambiguous data. persist_export takes
    (customer, principal, args, payload) and returns revision and export_id;
    it owns durable idempotency and must reject conflicting key reuse. Both
    callbacks operate in the host's transaction and must roll back on failure.
    """
    def __init__(self, reader, permission, load_binding, persist_export):
        if not isinstance(reader, SQLiteRevisionReader) or not all(callable(x) for x in (permission, load_binding, persist_export)):
            raise ConfigurationError('reader, permission, binding store and export store required')
        self.reader, self.permission = reader, permission
        self.load_binding, self.persist_export = load_binding, persist_export
        self._pending = None

    def __call__(self, phase, customer, principal, args, payload=None):
        if (not isinstance(args, dict) or set(args) != {'revision', 'idempotencyKey'}
                or not all(_text(x) for x in (customer, principal, args['revision'], args['idempotencyKey']))):
            raise EvidenceError('invalid export request')
        if phase == 'resolve' and payload is None:
            self._pending = None
            binding = self.load_binding(customer, principal, args['revision'])
            if (not isinstance(binding, dict) or set(binding) != {'document_id', 'revision', 'fact_ids', 'digest'}
                    or binding['revision'] != args['revision'] or not _text(binding['digest'])):
                raise EvidenceError('invalid answer binding')
            _authorize(self.permission, customer, principal, binding['document_id'], 'export')
            evidence = answer(self.reader, self.permission, customer=customer, principal=principal,
                              document=binding['document_id'], revision=binding['revision'], fact_ids=binding['fact_ids'])
            if evidence_digest(evidence) != binding['digest']:
                raise EvidenceError('answer evidence changed')
            self._pending = (customer, principal, deepcopy(args), deepcopy(binding))
            return dict(document_id=binding['document_id'], fact_ids=deepcopy(binding['fact_ids']))
        if phase == 'commit' and self._pending is not None:
            c, p, original, binding = self._pending
            self._pending = None
            if (customer, principal, args) != (c, p, original) or not isinstance(payload, bytes):
                raise EvidenceError('export operation mismatch')
            try:
                evidence = json.loads(payload)
                if evidence_digest(evidence) != binding['digest']:
                    raise EvidenceError('export evidence mismatch')
            except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
                raise EvidenceError('invalid export evidence') from exc
            _authorize(self.permission, customer, principal, binding['document_id'], 'export')
            result = self.persist_export(customer, principal, deepcopy(args), payload)
            if (not isinstance(result, dict) or result.get('revision') != args['revision']
                    or not _text(result.get('export_id'))):
                raise EvidenceError('invalid export receipt')
            _authorize(self.permission, customer, principal, binding['document_id'], 'export')
            return result
        raise EvidenceError('invalid export phase')
