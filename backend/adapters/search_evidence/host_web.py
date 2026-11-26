"""Trusted execution's search_public port and detached unread discovery export.

This boundary carries native capability data past semantic normalization. It
creates no fetched source, material, evidence, ROS query or scholarly decision.
Construction policy is host-only; search tool input selects only query text.
"""
import asyncio
from collections.abc import Mapping, Sequence
from copy import deepcopy
import importlib
import re

from adapters.capability_contracts import CapabilityResult
from .mcp_server import default_providers
from .occurrence import query_digest
from .providers._common import failure, public_scope
from .ref_binding import ScopedRefRegistry, normalize_scope
from .service import SearchService


def _load_image_discovery():
    """Lazy import of W04 image discovery modules so standalone tests stay clean."""
    modules = {}
    for key, mod_path in (
        ('image_base', 'adapters.search_evidence.providers.image_base'),
        ('searxng_images', 'adapters.search_evidence.providers.searxng_images'),
        ('page_images', 'adapters.search_evidence.providers.page_images'),
    ):
        try:
            modules[key] = importlib.import_module(mod_path)
        except ImportError:
            modules[key] = None
    return modules


def _load_image_ranking():
    """Lazy import of W05 image_ranking so standalone tests work before/after merge."""
    try:
        return importlib.import_module('adapters.search_evidence.image_ranking')
    except ImportError:
        return None


def default_image_providers(host_ctx):
    """Build host-configured replaceable image providers without altering web defaults."""
    ctx = host_ctx if isinstance(host_ctx, Mapping) else {}
    mods = _load_image_discovery()
    providers = []

    page_mod = mods.get('page_images')
    if page_mod is not None and hasattr(page_mod, 'PageImageProvider'):
        snapshots = ctx.get('page_snapshots')
        page_urls = ctx.get('page_urls')
        fetch_port = ctx.get('fetch_port')
        if snapshots is not None:
            providers.append(page_mod.PageImageProvider(pages=snapshots, host_ctx=ctx))
        elif page_urls and fetch_port is not None:
            providers.append(page_mod.PageImageProvider(fetch_port=fetch_port, urls=page_urls, host_ctx=ctx))

    searx_mod = mods.get('searxng_images')
    if searx_mod is not None and hasattr(searx_mod, 'SearXNGImageProvider'):
        # Gracefully returns `unavailable` with zero network I/O when unconfigured.
        providers.append(searx_mod.SearXNGImageProvider(host_ctx=ctx))

    return tuple(providers)


async def _fallback_discover_images(query, providers, *, host_ctx, mode):
    """Resilient fallback runner if W04 ImageSearchService is not yet merged."""
    if not providers:
        return failure('image_search_service', 'providers_unconfigured')
    scope = deepcopy(host_ctx['scope'])
    budget = deepcopy(dict(host_ctx['budget']))
    cancel = host_ctx.get('cancel')
    candidates, occurrences, gaps, usage_refs = [], [], [], []
    auth_needed = False
    for provider in providers:
        if cancel is not None and cancel.is_set():
            gaps.append({'provider': getattr(provider, 'name', 'unknown'), 'code': 'cancelled'})
            break
        try:
            reply = await provider.search_images(query, scope=deepcopy(scope), budget=deepcopy(budget), cancel=cancel)
            if not isinstance(reply, CapabilityResult):
                raise ValueError('invalid_provider_result')
            reply_dict = reply.to_dict()
            usage_refs.extend(reply_dict['usage_refs'])
            auth_needed |= reply.status == 'needs_authorization'
            for gap in reply_dict['gaps']:
                gaps.append({'provider': getattr(provider, 'name', 'unknown'), 'code': reply.status, 'detail': gap})
            if reply.status in ('ok', 'partial') and isinstance(reply_dict['data'], Mapping):
                rows = list(reply_dict['data'].get('candidates') or ())
                candidates.extend(rows)
                for row in rows:
                    if isinstance(row, Mapping):
                        occurrences.extend(row.get('occurrences') or ())
        except asyncio.CancelledError:
            raise
        except Exception:
            gaps.append({'provider': getattr(provider, 'name', 'unknown'), 'code': 'provider_failed'})
        if mode == 'lookup' and candidates:
            break
    if not candidates and not gaps:
        return CapabilityResult('empty', None, (), (), tuple(usage_refs), None)
    status = ('ok' if candidates and not gaps else
              'partial' if candidates else
              'needs_authorization' if auth_needed else 'unavailable')
    data = {'candidates': candidates, 'occurrences': occurrences, 'body_read': False, 'visual_verified': False} if candidates else None
    return CapabilityResult(status, data, (), tuple(gaps), tuple(usage_refs), None)


async def run_image_search(
    query,
    *,
    host_ctx,
    providers=None,
    mode='coverage',
    limit=10,
    freshness=None,
) -> CapabilityResult:
    """Discover, rank (if W05 available), and optionally ref-bind public image candidates."""
    if not isinstance(host_ctx, Mapping):
        return failure('image_search', 'invalid_host_policy')
    if any(not isinstance(host_ctx.get(k), str) or not host_ctx[k].strip() for k in ('owner_ref', 'task_ref')):
        return failure('image_search', 'trusted_bindings_required')
    if not isinstance(query, str) or not query.strip() or len(query) > 8000 or any(ord(c) < 32 or ord(c) == 127 for c in query):
        return failure('image_search', 'invalid_query')
    if mode not in ('lookup', 'coverage'):
        return failure('image_search', 'invalid_mode')
    if type(limit) is not int or not 1 <= limit <= 50:
        return failure('image_search', 'invalid_limit')
    if not isinstance(host_ctx.get('scope'), Mapping) or not isinstance(host_ctx.get('budget'), Mapping):
        return failure('image_search', 'image_search_host_policy_unconfigured')

    effective_ctx = dict(host_ctx)
    effective_budget = dict(host_ctx['budget'])
    effective_budget['max_results'] = min(limit, effective_budget.get('max_results', limit)) if isinstance(effective_budget.get('max_results'), int) and effective_budget['max_results'] > 0 else limit
    effective_ctx['budget'] = effective_budget

    selected = tuple(providers) if providers is not None else tuple(
        host_ctx['image_providers'] if 'image_providers' in host_ctx else default_image_providers(effective_ctx)
    )
    if not selected:
        return failure('image_search', 'image_providers_unconfigured', 'unavailable')

    mods = _load_image_discovery()
    image_base = mods.get('image_base')
    if image_base is not None and hasattr(image_base, 'discover_images'):
        raw_result = await image_base.discover_images(
            query.strip(),
            host_ctx=effective_ctx,
            providers=selected,
            mode=mode,
        )
    else:
        raw_result = await _fallback_discover_images(query.strip(), selected, host_ctx=effective_ctx, mode=mode)

    raw_dict = raw_result.to_dict()
    raw_data = raw_dict.get('data')
    if raw_result.status not in ('ok', 'partial') or not isinstance(raw_data, Mapping):
        return raw_result

    candidates = [deepcopy(c) for c in (raw_data.get('candidates') or ()) if isinstance(c, Mapping)]
    ranking_mod = _load_image_ranking()
    if candidates and ranking_mod is not None and callable(getattr(ranking_mod, 'rank_images', None)):
        try:
            ranked = ranking_mod.rank_images(
                query.strip(),
                candidates,
                host_ctx=effective_ctx,
                policy=effective_ctx.get('image_ranking_policy'),
            )
            if isinstance(ranked, list):
                candidates = ranked
        except Exception:
            # Ranking failure must not silently discard valid discovered candidates.
            pass

    candidates = candidates[:limit]

    # Bind host-issued scoped refs when a trusted ref_registry + ref_scope are supplied.
    registry = effective_ctx.get('ref_registry')
    ref_scope = effective_ctx.get('ref_scope')
    issued_refs = []
    if isinstance(registry, ScopedRefRegistry) and ref_scope is not None:
        sc = normalize_scope(ref_scope)
        bound_candidates = []
        for cand in candidates:
            try:
                binding = registry.issue_image_ref(cand, scope=sc)
                enriched = dict(cand)
                enriched['ref'] = binding['ref']
                enriched['source_ref'] = binding['source_ref']
                enriched['read_depth'] = binding['read_depth']
                enriched['visual_verified'] = binding['visual_verified']
                bound_candidates.append(enriched)
                issued_refs.append(binding)
            except (ValueError, PermissionError):
                continue
        candidates = bound_candidates

    data = {
        'query': query.strip(),
        'mode': mode,
        'freshness': freshness,
        'candidates': candidates,
        'occurrences': list(raw_data.get('occurrences') or ()),
        'body_read': False,
        'visual_verified': False,
        'issued_refs': [b['ref'] for b in issued_refs],
    }
    return CapabilityResult(
        raw_result.status,
        data,
        tuple(b['ref'] for b in issued_refs),
        tuple(raw_dict['gaps']),
        tuple(raw_dict['usage_refs']),
        raw_result.job_ref,
    )


def resolve_media_ref(ref_id, *, host_ctx, include_occurrences=True) -> CapabilityResult:
    """Resolve a host-issued scoped media/source/evidence ref under strict scope fencing."""
    if not isinstance(host_ctx, Mapping):
        return failure('resolve_media_ref', 'invalid_host_policy')
    if any(not isinstance(host_ctx.get(k), str) or not host_ctx[k].strip() for k in ('owner_ref', 'task_ref')):
        return failure('resolve_media_ref', 'trusted_bindings_required')
    if not isinstance(ref_id, str) or not ref_id.strip():
        return failure('resolve_media_ref', 'invalid_ref')

    ref_scope = host_ctx.get('ref_scope')
    registry = host_ctx.get('ref_registry')
    custom_resolver = host_ctx.get('resolve_ref')
    if ref_scope is None or (not isinstance(registry, ScopedRefRegistry) and not callable(custom_resolver)):
        return failure('resolve_media_ref', 'media_ref_resolver_unconfigured', 'unavailable')

    sc = normalize_scope(ref_scope)
    if isinstance(registry, ScopedRefRegistry):
        resolved = registry.resolve_ref(ref_id.strip(), scope=sc, return_unverified=True)
    else:
        raw = custom_resolver(ref_id.strip(), sc)
        resolved = raw if isinstance(raw, Mapping) else {
            'ref': ref_id.strip(), 'status': 'unverified', 'verified': False, 'unverified': True, 'reason': 'not_found',
        }

    if not isinstance(resolved, Mapping) or resolved.get('unverified') is True or resolved.get('verified') is not True:
        payload = {
            'ref': ref_id.strip(),
            'status': 'unverified',
            'verified': False,
            'unverified': True,
            'reason': (resolved.get('reason') if isinstance(resolved, Mapping) else None) or 'unverified',
            'binding': None,
        }
        return CapabilityResult('partial', payload, (), ({'code': 'ref_unverified', 'ref': ref_id.strip()},), (), None)

    binding = deepcopy(dict(resolved))
    if not include_occurrences and 'occurrences' in binding:
        binding['occurrence_count'] = len(binding['occurrences'])
        binding['occurrences'] = []
    return CapabilityResult(
        'ok',
        {
            'ref': binding['ref'],
            'status': binding.get('status', 'active'),
            'verified': True,
            'unverified': False,
            'binding': binding,
        },
        (binding['ref'],),
        (),
        (),
        None,
    )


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


class _MeteredImageProvider:
    def __init__(self, provider, port):
        self.provider, self.port, self.name = provider, port, provider.name

    async def search_images(self, *args, **kwargs):
        port = self.port
        if port.stop.is_set():
            return failure(self.name, 'cancelled', 'partial')
        if port.used >= port.limit:
            return failure(self.name, 'budget_exhausted', 'partial')
        port.used += 1
        return await self.provider.search_images(*args, **kwargs)


class NativeSearchPublicPort:
    def __init__(self, request, *, owner_ref, task_ref, cancel, current_authority,
                 allowed_domains=(), mode='lookup', host_cap=None, providers=None,
                 image_providers=None):
        self.execution_id = request.execution_id
        self.owner_ref, self.task_ref = owner_ref, task_ref
        self.cancel, self.current_authority = cancel, current_authority
        self.mode, self.used, self.limit = mode, 0, 0
        self._exports, self._lock = [], asyncio.Lock()
        self._providers = None if providers is None else tuple(providers)
        self._image_providers = None if image_providers is None else tuple(image_providers)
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

    async def search_images(
        self,
        query,
        *,
        allowed_domains=(),
        mode='coverage',
        limit=10,
        freshness=None,
        page_snapshots=None,
        ref_registry=None,
        ref_scope=None,
    ):
        """Metered, authority-fenced image discovery with optional scoped ref binding."""
        async with self._lock:
            code = self._invalid
            if not self._authorized():
                code = 'current_authority_unavailable'
            elif self.cancel.is_set():
                code = 'cancelled'
            try:
                domains = _intersect(self.domains, public_scope(
                    {'access': 'public', 'allowed_domains': allowed_domains}))
            except (ValueError, TypeError):
                domains, code = (), 'domains_disjoint' if code is None else code
            if code is not None:
                capability = failure('host_web', code)
            else:
                ctx = dict(
                    owner_ref=self.owner_ref,
                    task_ref=self.task_ref,
                    scope={'access': 'public', 'allowed_domains': list(domains)},
                    budget={
                        'provider_requests': self.limit - self.used,
                        'timeout_s': 10,
                        'max_bytes': 200000,
                        'max_results': limit if type(limit) is int and 1 <= limit <= 50 else 10,
                    },
                    cancel=self.stop,
                )
                if page_snapshots is not None:
                    ctx['page_snapshots'] = page_snapshots
                if ref_registry is not None and ref_scope is not None:
                    ctx['ref_registry'] = ref_registry
                    ctx['ref_scope'] = ref_scope
                raw_providers = (
                    self._image_providers
                    if self._image_providers is not None
                    else default_image_providers(ctx)
                )
                metered = tuple(_MeteredImageProvider(p, self) for p in raw_providers)
                capability = await run_image_search(
                    query,
                    host_ctx=ctx,
                    providers=metered,
                    mode=mode,
                    limit=limit,
                    freshness=freshness,
                )
                if not self._authorized():
                    capability = failure('host_web', 'current_authority_unavailable')
            snapshot = capability.to_dict()
            export = dict(
                schema='image-discovery-export/v1',
                execution_id=self.execution_id,
                query=query if isinstance(query, str) else None,
                query_digest=query_digest(query) if isinstance(query, str) else None,
                mode=mode,
                capability_result=snapshot,
                body_read=False,
                visual_verified=False,
                material_refs=[],
                evidence_refs=list(snapshot.get('evidence_refs') or ()),
                native_calls={'used': self.used, 'limit': self.limit},
            )
            self._exports.append(deepcopy(export))
            gaps = ['image_visual_unverified']
            for gap in snapshot['gaps']:
                g_code = gap.get('code') if isinstance(gap, dict) else None
                if isinstance(g_code, str) and re.fullmatch('[a-z_]+', g_code):
                    gaps.append('image_' + g_code)
            status = 'ok' if capability.status == 'empty' else (
                'partial' if capability.status in ('ok', 'partial') and
                isinstance(capability.data, Mapping) and capability.data.get('candidates') else 'unknown')
            return dict(
                status=status,
                sources=[],
                coverage_gaps=list(dict.fromkeys(gaps)),
                discovery=deepcopy(export),
            )
