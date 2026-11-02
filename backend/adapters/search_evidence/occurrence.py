"""Response-only discovery provenance and non-authoritative resume selectors."""
from collections.abc import Mapping
import hashlib
import json


CONTINUATION_FIELDS = frozenset(('query_digest', 'mode', 'provider_index', 'provider', 'cursor'))


def query_digest(query):
    return hashlib.sha256(query.encode('utf-8')).hexdigest()


def valid_cursor(cursor):
    return cursor is None or (isinstance(cursor, str) and 0 < len(cursor) <= 8192
                              and not any(ord(c) < 32 for c in cursor))


def continuation_for(digest, mode, index, provider, cursor=None):
    return dict(query_digest=digest, mode=mode, provider_index=index, provider=provider, cursor=cursor)


def validate_continuation(token, *, digest, mode, providers):
    if not isinstance(token, Mapping) or set(token) != CONTINUATION_FIELDS:
        raise ValueError('invalid_continuation')
    index = token['provider_index']
    if (token['query_digest'] != digest or token['mode'] != mode
            or type(index) is not int or not 0 <= index < len(providers)
            or token['provider'] != providers[index].name or not valid_cursor(token['cursor'])):
        raise ValueError('continuation_mismatch')
    return index, token['cursor']


def occurrence(candidate, *, provider, digest, rank, cursor=None):
    return dict(provider=provider, query_digest=digest,
                source_id=candidate.get('source_id') or candidate['url'],
                url=candidate['url'], title=candidate['title'], snippet=candidate['snippet'],
                page_or_cursor=candidate.get('page_or_cursor', cursor),
                rank=candidate.get('rank', rank),
                observed_at=candidate.get('observed_at', candidate['retrieved_at']))


def append_unique(target, seen, value):
    key = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    if key not in seen:
        seen.add(key)
        target.append(value)
