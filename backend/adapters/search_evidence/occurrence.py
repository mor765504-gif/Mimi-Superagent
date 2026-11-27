"""Response-only discovery provenance and non-authoritative resume selectors."""
from collections.abc import Mapping
import hashlib
import json
import re


CONTINUATION_FIELDS = frozenset(('query_digest', 'mode', 'provider_index', 'provider', 'cursor'))
OPTIONAL_CONTINUATION_FIELDS = frozenset(('visited_cursor_digests',))
MAX_VISITED_CURSOR_DIGESTS = 64
_CURSOR_DIGEST_RE = re.compile(r'^[0-9a-f]{16,64}$')


def query_digest(query):
    return hashlib.sha256(query.encode('utf-8')).hexdigest()


def valid_cursor(cursor):
    return cursor is None or (isinstance(cursor, str) and 0 < len(cursor) <= 8192
                              and not any(ord(c) < 32 for c in cursor))


def canonical_cursor(cursor):
    """Normalize initial page cursor (None and '*') to a single canonical key."""
    return '*' if cursor is None else cursor


def cursor_digest(cursor):
    return hashlib.sha256(canonical_cursor(cursor).encode('utf-8')).hexdigest()[:32]


def valid_visited_cursor_digests(digests):
    if not isinstance(digests, (list, tuple)) or len(digests) > MAX_VISITED_CURSOR_DIGESTS:
        return False
    return all(isinstance(d, str) and _CURSOR_DIGEST_RE.fullmatch(d) is not None for d in digests)


def bound_visited_cursor_digests(digests):
    unique = []
    seen = set()
    for d in digests:
        if d not in seen:
            seen.add(d)
            unique.append(d)
    if len(unique) <= MAX_VISITED_CURSOR_DIGESTS:
        return unique
    # Preserve initial cursor digest plus most recent window to break cycles cleanly.
    return [unique[0]] + unique[-(MAX_VISITED_CURSOR_DIGESTS - 1):]


def continuation_for(digest, mode, index, provider, cursor=None, visited_cursor_digests=None):
    token = dict(query_digest=digest, mode=mode, provider_index=index, provider=provider, cursor=cursor)
    if visited_cursor_digests:
        token['visited_cursor_digests'] = bound_visited_cursor_digests(visited_cursor_digests)
    return token


def validate_continuation(token, *, digest, mode, providers):
    if not isinstance(token, Mapping):
        raise ValueError('invalid_continuation')
    keys = set(token)
    if not (CONTINUATION_FIELDS <= keys <= (CONTINUATION_FIELDS | OPTIONAL_CONTINUATION_FIELDS)):
        raise ValueError('invalid_continuation')
    index = token['provider_index']
    if (token['query_digest'] != digest or token['mode'] != mode
            or type(index) is not int or not 0 <= index < len(providers)
            or token['provider'] != providers[index].name or not valid_cursor(token['cursor'])):
        raise ValueError('continuation_mismatch')
    if 'visited_cursor_digests' in token and not valid_visited_cursor_digests(token['visited_cursor_digests']):
        raise ValueError('invalid_continuation')
    return index, token['cursor']


def continuation_visited_digests(token):
    if isinstance(token, Mapping) and 'visited_cursor_digests' in token:
        return bound_visited_cursor_digests(token['visited_cursor_digests'])
    return []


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
