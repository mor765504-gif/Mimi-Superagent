"""Trusted execution's search_public port and detached unread discovery export.

This boundary carries native capability data past semantic normalization. It
creates no fetched source, material, evidence, ROS query or scholarly decision.
Construction policy is host-only; search tool input selects only query text.
"""
import asyncio
from collections.abc import Mapping
from copy import deepcopy
import re

from .mcp_server import default_providers
from .occurrence import query_digest
from .providers._common import failure, public_scope
from .service import SearchService


def _intersect(left, right):
    # Empty means unrestricted only at the input boundary. An empty overlap of
    # two restrictions is a denial, never a new unrestricted scope.
    if not left:
        return right
    if not right:
        return left
    overlap = []
    for a in left:
        for b in right:
            narrow = a if a == b or a.endswith('.' + b) else b if b.endswith('.' + a) else None
            if narrow is not None and narrow not in overlap:
                overlap.append(narrow)
    if not overlap:
        raise ValueError('domains_disjoint')
    return tuple(overlap)


class _Stop:
    def __init__(self, port):
        self.port = port

    def is_set(self):
        return not self.port._authorized() or self.port.cancel.is_set()


class _MeteredProvider:
    def __init__(self, provider, port):
        self.provider, self.port, self.name = provider, port, provider.name

    async def search(self, *args, **kwargs):
        port = self.port
        if port.stop.is_set():
            return failure(self.name, 'cancelled', 'partial')
        if port.used >= port.limit:
            return failure(self.name, 'budget_exhausted', 'partial')
        # Debit before invoking a provider, including missing ports, failed
        # responses, timeouts and every cursor page. The search lock shares this
        # counter across all search_public calls in this actual execution.
        port.used += 1
        return await self.provider.search(*args, **kwargs)


class NativeSearchPublicPort:
    def __init__(self, request, *, owner_ref, task_ref, cancel, current_authority,
                 allowed_domains=(), mode='lookup', host_cap=None, providers=None):
        self.execution_id = request.execution_id
        self.owner_ref, self.task_ref = owner_ref, task_ref
        self.cancel, self.current_authority = cancel, current_authority
        self.mode, self.used, self.limit = mode, 0, 0
        self._exports, self._lock = [], asyncio.Lock()
        self._providers = None if providers is None else tuple(providers)
        self._invalid, self.domains = None, ()
        self.stop = _Stop(self)
        try:
            if (not isinstance(self.execution_id, str) or not self.execution_id
                    or request.task_kind != 'public_research'
                    or any(not isinstance(v, str) or not v.strip() for v in (owner_ref, task_ref))
                    or not callable(current_authority) or not callable(getattr(cancel, 'is_set', None))):
                raise ValueError('invalid_execution_binding')
            if not isinstance(request.budget, Mapping):
                raise ValueError('invalid_web_budget')
            cap = request.budget.get('web_calls')
            if type(cap) is not int or not 0 <= cap <= 16:
                raise ValueError('invalid_web_budget')
            if host_cap is not None:
                if type(host_cap) is not int or not 0 <= host_cap <= 16:
                    raise ValueError('invalid_host_cap')
                cap = min(cap, host_cap)
            if mode not in ('lookup', 'coverage'):
                raise ValueError('invalid_retrieval_mode')
            host_domains = public_scope({'access':'public', 'allowed_domains':allowed_domains})
            request_domains = public_scope({'access':'public',
                'allowed_domains':request.input_payload.get('allowed_domains', ())})
            self.domains = _intersect(host_domains, request_domains)
            self.limit = cap
        except (ValueError, TypeError, AttributeError) as error:
            code = str(error)
            self._invalid = code if code in ('invalid_web_budget', 'invalid_host_cap',
                'invalid_retrieval_mode', 'invalid_execution_binding', 'domains_disjoint') else 'invalid_host_policy'

    def _authorized(self):
        try:
            return self.current_authority() is True
        except Exception:
            return False

    def discovery_exports(self, execution_id):
        if execution_id != self.execution_id or not self._authorized() or self.cancel.is_set():
            raise ValueError('discovery_execution_unavailable')
        return deepcopy(self._exports)

    async def search_public(self, query, *, allowed_domains, continuation=None):
        async with self._lock:
            code = self._invalid
            if not self._authorized():
                code = 'current_authority_unavailable'
            elif self.cancel.is_set():
                code = 'cancelled'
            try:
                domains = _intersect(self.domains, public_scope(
                    {'access':'public', 'allowed_domains':allowed_domains}))
            except (ValueError, TypeError):
                domains, code = (), 'domains_disjoint' if code is None else code
            if code is not None:
                capability = failure('host_web', code)
            else:
                if self._providers is None:
                    self._providers = default_providers({})
                service = SearchService(_MeteredProvider(p, self) for p in self._providers)
                ctx = dict(owner_ref=self.owner_ref, task_ref=self.task_ref,
                    scope={'access':'public','allowed_domains':list(domains)},
                    budget={'provider_requests':self.limit-self.used,'timeout_s':10,
                            'max_bytes':200000,'max_results':5}, cancel=self.stop)
                capability = await service.search(query, None, None, None, host_ctx=ctx,
                                                  mode=self.mode, continuation=continuation)
                # Revocation hides in-flight data. Cooperative cancellation can
                # retain a partial page for diagnostics, but the accessor and
                # existing Core active-attempt fence prevent its publication.
                if not self._authorized():
                    capability = failure('host_web', 'current_authority_unavailable')
            snapshot = capability.to_dict()
            export = dict(schema='discovery-export/v1', execution_id=self.execution_id,
                query=query if isinstance(query, str) else None,
                query_digest=query_digest(query) if isinstance(query, str) else None,
                mode=self.mode, capability_result=snapshot, body_read=False,
                material_refs=[], evidence_refs=[], native_calls={'used':self.used,'limit':self.limit})
            self._exports.append(deepcopy(export))
            gaps = ['discovery_body_unread']
            for gap in snapshot['gaps']:
                code = gap.get('code') if isinstance(gap, dict) else None
                if isinstance(code, str) and re.fullmatch('[a-z_]+', code):
                    gaps.append('discovery_' + code)
            status = 'ok' if capability.status == 'empty' else (
                'partial' if capability.status in ('ok', 'partial') and
                isinstance(capability.data, Mapping) and capability.data.get('candidates') else 'unknown')
            return dict(status=status, sources=[], coverage_gaps=list(dict.fromkeys(gaps)),
                        discovery=deepcopy(export))
