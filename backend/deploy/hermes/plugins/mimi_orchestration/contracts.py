"""Small JSON-only v1 contract helpers; trusted host context is never model input."""
import hashlib
import json


class ContractError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def stable_id(*parts):
    return hashlib.sha256(canonical(parts).encode()).hexdigest()


def claims(value):
    if isinstance(value, list):
        pairs = [(v['resource_key'], v.get('units', 1)) for v in value]
        if len({k for k, _ in pairs}) != len(pairs):
            raise ContractError('RESOURCE_INVALID')
        value = dict(pairs)
    if not isinstance(value, dict) or any(not isinstance(k, str) or not k.strip() or
            type(v) is not int or v <= 0 for k, v in value.items()):
        raise ContractError('RESOURCE_INVALID')
    return dict(sorted(value.items()))


def response(request_id, outcome, refs=None, revision=None, waiting_reason=None):
    return dict(request_id=request_id, outcome=outcome, refs=refs or {},
                revision=revision, waiting_reason=waiting_reason)
