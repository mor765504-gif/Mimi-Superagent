"""Trusted-host composition of bounded, sequential candidate discovery."""
import asyncio
from collections.abc import Mapping
from copy import deepcopy

from adapters.capability_contracts import CapabilityResult, strip_model_supplied_bindings
from .occurrence import (query_digest, continuation_for, validate_continuation,
                         continuation_visited_digests, cursor_digest, bound_visited_cursor_digests,
                         valid_cursor, occurrence, append_unique)
from .providers._common import (authorization_error, cancelled, failure,
                               project_candidates, public_scope, timeout_budget)


class SearchService:
    def __init__(self, providers):
        # Construction is a trusted host operation, never model JSON.
        self.providers = tuple(providers)
        names = [provider.name for provider in self.providers]
        if any(not isinstance(name, str) or not name.strip() for name in names) or len(set(names)) != len(names):
            raise ValueError('providers require unique names')

    async def search(self, query, scope, freshness, budget, *, host_ctx, mode="lookup", continuation=None) -> CapabilityResult:
        try:
            # Strip every model-supplied JSON argument before interpreting it.
            cleaned = strip_model_supplied_bindings(dict(query=query, scope=scope,
                                                         freshness=freshness, budget=budget))
            if mode not in ('lookup', 'coverage'):
                raise ValueError('invalid_mode')
            question = cleaned['query']
            if isinstance(question, Mapping):
                question = question.get('query')
            if (not isinstance(question, str) or not question.strip() or len(question) > 8000
                    or any(ord(c) < 32 for c in question)):
                raise ValueError('invalid_query')
            if not isinstance(host_ctx, Mapping):
                raise ValueError('trusted_host_required')
            owner, task = host_ctx.get('owner_ref'), host_ctx.get('task_ref')
            if any(not isinstance(v, str) or not v.strip() for v in (owner, task)):
                raise ValueError('trusted_bindings_required')
            trusted_scope = deepcopy(host_ctx['scope'])
            domains = public_scope(trusted_scope)
            if not isinstance(host_ctx['budget'], Mapping):
                raise ValueError('invalid_budget')
            trusted_budget = deepcopy(dict(host_ctx['budget']))
            limit = trusted_budget.get('provider_requests')
            if type(limit) is not int or limit < 0:
                raise ValueError('invalid_budget')
            timeout = timeout_budget(trusted_budget)
            credentials = host_ctx.get('credential_refs', {})
            if not isinstance(credentials, Mapping) or any(
                    not isinstance(k, str) or (v is not None and
                    (not isinstance(v, str) or not v.strip())) for k, v in credentials.items()):
                raise ValueError('invalid_credentials')
            credentials = dict(credentials)
            cancel = host_ctx.get('cancel')
            if cancel is not None and not callable(getattr(cancel, 'is_set', None)):
                raise ValueError('invalid_cancel')
            requested_freshness = strip_model_supplied_bindings(
                host_ctx.get('freshness', cleaned['freshness']))
        except (ValueError, KeyError, TypeError):
            return failure('search_service', 'invalid_host_or_query')
        if not self.providers:
            return failure('search_service', 'providers_unconfigured')

        digest = query_digest(question)
        index, cursor = 0, None
        visited_by_provider = {}
        if continuation is not None:
            try:
                index, cursor = validate_continuation(continuation, digest=digest,
                                                      mode=mode, providers=self.providers)
                restored_digests = continuation_visited_digests(continuation)
                if restored_digests:
                    visited_by_provider[index] = restored_digests
            except (ValueError, TypeError, KeyError):
                return failure('search_service', 'invalid_continuation')
        candidates, occurrences, gaps, usage_refs = [], [], [], []
        seen_occurrences = set()
        calls = 0
        authorization_needed, incomplete = False, False
        continuation = None
        while index < len(self.providers):
            provider = self.providers[index]
            seen_digests = visited_by_provider.setdefault(index, [])
            if cancelled(cancel) or calls >= limit:
                incomplete = True
                code = 'cancelled' if cancelled(cancel) else 'budget_exhausted'
                gaps.append({'provider': provider.name, 'code': code})
                continuation = continuation_for(digest, mode, index, provider.name, cursor,
                                                visited_cursor_digests=seen_digests)
                break
            cur_digest = cursor_digest(cursor)
            if cur_digest in seen_digests:
                gaps.append({'provider': provider.name, 'code': 'cursor_repeated'})
                index, cursor = index + 1, None
                continue
            seen_digests.append(cur_digest)
            visited_by_provider[index] = bound_visited_cursor_digests(seen_digests)
            seen_digests = visited_by_provider[index]
            bindings = deepcopy(trusted_budget)
            bindings.pop('cursor', None)  # only the validated selector can resume a page
            if cursor is not None:
                bindings['cursor'] = cursor
            bindings['provider_requests'] = limit - calls
            bindings.update(owner_ref=owner, task_ref=task,
                            credential_ref=credentials.get(provider.name))
            calls += 1
            next_cursor = None
            try:
                reply = await asyncio.wait_for(provider.search(question, deepcopy(trusted_scope),
                    deepcopy(requested_freshness), bindings, cancel=cancel), timeout)
                if not isinstance(reply, CapabilityResult):
                    raise ValueError('invalid_provider_result')
                reply.validate()
                usage_refs.extend(reply.usage_refs)
                authorization_needed |= reply.status == 'needs_authorization'
                gaps.extend({'provider': provider.name, 'code': reply.status,
                             'detail': strip_model_supplied_bindings(gap)} for gap in reply.gaps)
                if reply.status in ('ok', 'partial'):
                    if not isinstance(reply.data, Mapping):
                        raise ValueError('invalid_provider_result')
                    raw_rows = reply.data.get('candidates')
                    rows, rejected = project_candidates(provider.name, raw_rows, domains)
                    gaps.extend(rejected)
                    candidates.extend(rows)
                    # Project each original row so rejected rows cannot shift source rank.
                    for rank, raw in enumerate(raw_rows, 1):
                        projected, _ = project_candidates(provider.name, [raw], domains)
                        if projected:
                            append_unique(occurrences, seen_occurrences, occurrence(projected[0],
                                provider=provider.name, digest=digest, rank=rank, cursor=cursor))
                    if not rows and not rejected:
                        gaps.append({'provider': provider.name, 'code': 'no_candidates_unconfirmed'})
                    if reply.status == 'partial' and not reply.gaps and not rejected:
                        gaps.append({'provider': provider.name, 'code': 'partial'})
                elif reply.status != 'empty' and not reply.gaps:
                    gaps.append({'provider': provider.name, 'code': reply.status})
                if reply.status in ('ok', 'partial', 'empty') and isinstance(reply.data, Mapping):
                    proposed = reply.data.get('cursor')
                    if not valid_cursor(proposed):
                        gaps.append({'provider': provider.name, 'code': 'cursor_invalid'})
                    elif proposed is not None and cursor_digest(proposed) in seen_digests:
                        gaps.append({'provider': provider.name, 'code': 'cursor_repeated'})
                    else:
                        next_cursor = proposed
            except Exception as error:
                auth = authorization_error(error)
                authorization_needed |= auth
                gaps.append({'provider': provider.name,
                             'code': 'needs_authorization' if auth else 'provider_failed'})
            if next_cursor is None:
                index, cursor = index + 1, None
            else:
                cursor = next_cursor
            if cancelled(cancel):
                incomplete = True
                gaps.append({'provider': provider.name, 'code': 'cancelled'})
                if index < len(self.providers):
                    continuation = continuation_for(digest, mode, index, self.providers[index].name, cursor,
                                                    visited_cursor_digests=visited_by_provider.get(index))
                break
            if mode == 'lookup' and candidates:
                if index < len(self.providers):
                    continuation = continuation_for(digest, mode, index, self.providers[index].name, cursor,
                                                    visited_cursor_digests=visited_by_provider.get(index))
                break

        if not candidates and not gaps:
            return CapabilityResult('empty', None, (), (), tuple(usage_refs), None)
        status = ('partial' if candidates or incomplete else
                  'needs_authorization' if authorization_needed else 'unavailable')
        if candidates and not gaps:
            status = 'ok'
        data = {'candidates': candidates, 'occurrences': occurrences, 'body_read': False,
                'continuation': continuation}
        return CapabilityResult(status, data, (), tuple(gaps), tuple(usage_refs), None)


async def search(query, scope, freshness, budget, *, host_ctx, mode="lookup", continuation=None) -> CapabilityResult:
    """Host supplies provider instances; there is no automatic network fallback."""
    if not isinstance(host_ctx, Mapping):
        return failure('search_service', 'invalid_host_or_query')
    return await SearchService(host_ctx.get('providers', ())).search(
        query, scope, freshness, budget, host_ctx=host_ctx, mode=mode, continuation=continuation)
