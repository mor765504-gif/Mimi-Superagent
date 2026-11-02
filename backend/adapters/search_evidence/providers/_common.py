"""Candidate-only projections; no material, fetching or persistence logic."""
from collections.abc import Mapping
from datetime import datetime, timezone
import math

from adapters.capability_contracts import CapabilityResult
from adapters.public_research.evidence import public_url


def cancelled(cancel):
    return cancel is not None and cancel.is_set()


def failure(name, code, status='unavailable', *, usage_refs=()):
    return CapabilityResult(status, None, (), ({'provider': name, 'code': code},),
                            usage_refs, None)


def authorization_error(error):
    code = getattr(error, 'status_code', None)
    if code is None:
        code = getattr(getattr(error, 'response', None), 'status_code', None)
    return code in (401, 403)


def public_scope(scope):
    if not isinstance(scope, Mapping) or scope.get('access') != 'public':
        raise ValueError('public_scope_required')
    domains = scope.get('allowed_domains', ())
    if (not isinstance(domains, (tuple, list)) or len(domains) > 20
            or any(not isinstance(d, str) or any(c in d for c in '/:@?# ')
                   or not public_url('https://' + d) for d in domains)):
        raise ValueError('invalid_domains')
    return tuple(d.lower().rstrip('.') for d in domains)


def positive_budget(budget, name, maximum):
    value = budget.get(name)
    if type(value) is not int or not 0 < value <= maximum:
        raise ValueError('invalid_budget')
    return value


def timeout_budget(budget):
    value = budget.get('timeout_s')
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 30:
        raise ValueError('invalid_timeout')
    return value


def project_candidates(name, rows, domains):
    """Copy only candidate fields; owner/claims/body never enter the result."""
    if not isinstance(rows, (list, tuple)) or len(rows) > 100:
        raise ValueError('invalid_candidates')
    candidates, gaps = [], []
    for row in rows:
        if not isinstance(row, Mapping) or not public_url(row.get('url'), domains):
            gaps.append({'provider': name, 'code': 'candidate_rejected'})
            continue
        title, snippet = row.get('title'), row.get('snippet', '')
        stamp = row.get('retrieved_at')
        try:
            if not isinstance(stamp, str) or datetime.fromisoformat(stamp.replace('Z', '+00:00')).utcoffset() is None:
                raise ValueError('invalid_timestamp')
        except ValueError:
            gaps.append({'provider': name, 'code': 'candidate_timestamp_invalid'})
            continue
        if not isinstance(title, str) or not title.strip() or not isinstance(snippet, str):
            gaps.append({'provider': name, 'code': 'candidate_rejected'})
            continue
        candidate = dict(url=row['url'], title=title[:300], snippet=snippet[:1000],
                         provider=name, retrieved_at=stamp)
        # Only explicit discovery metadata survives; never grants, bodies or instructions.
        for field in ('source_id', 'doi', 'page_or_cursor'):
            value = row.get(field)
            if isinstance(value, str) and 0 < len(value) <= 8192 and not any(ord(c) < 32 for c in value):
                candidate[field] = value
        rank = row.get('rank')
        if type(rank) is int and rank > 0:
            candidate['rank'] = rank
        observed = row.get('observed_at')
        try:
            if isinstance(observed, str) and datetime.fromisoformat(observed.replace('Z', '+00:00')).utcoffset() is not None:
                candidate['observed_at'] = observed
        except ValueError:
            pass
        candidates.append(candidate)
    return candidates, gaps


def candidate_result(name, rows, domains, *, gaps=(), usage_refs=(), freshness=None):
    candidates, rejected = project_candidates(name, rows, domains)
    all_gaps = list(gaps) + rejected
    if freshness not in (None, 'any'):
        all_gaps.append({'provider': name, 'code': 'freshness_unverified'})
    if not candidates:
        return CapabilityResult('unavailable', None, (),
            tuple(all_gaps or ({'provider': name, 'code': 'no_candidates_unconfirmed'},)),
            usage_refs, None)
    return CapabilityResult('partial' if all_gaps else 'ok',
        {'candidates': candidates, 'body_read': False}, (), tuple(all_gaps), usage_refs, None)


def retrieved_now():
    return datetime.now(timezone.utc).isoformat()
