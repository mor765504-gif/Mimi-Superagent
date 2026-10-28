"""Deterministic export from a freshly authorized fixed revision."""
import json
from .answers import answer, _authorize


def export(repository, permission, *, customer, principal, document, revision, fact_ids):
    _authorize(permission, customer, principal, document, 'export')
    result = answer(repository, permission, customer=customer, principal=principal,
                    document=document, revision=revision, fact_ids=fact_ids)
    payload = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    _authorize(permission, customer, principal, document, 'export')
    return payload
