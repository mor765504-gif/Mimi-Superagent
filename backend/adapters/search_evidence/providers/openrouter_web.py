"""Rollback bridge over WebAdapter; the injected execution owns network I/O."""
from dataclasses import replace
from uuid import uuid4
from collections.abc import Mapping

from adapters.capability_contracts import CapabilityResult
from adapters.public_research.web import WebAdapter
from ._common import (authorization_error, cancelled, candidate_result, failure,
                      public_scope, retrieved_now)


EXECUTION_LIMITS = ('model_requests', 'web_calls', 'local_calls', 'output_tokens')
AUTH_CODES = frozenset(('401', '403', 'http_401', 'http_403', 'unauthorized',
    'forbidden', 'needs_authorization', 'provider_auth_unavailable',
    'codex_auth_unavailable', 'codex_http_401', 'codex_http_403'))
CLAIM_GAPS = frozenset(('insufficient_evidence_not_proof_of_absence',
    'claim_without_source', 'unresolved_claim', 'conflicting_evidence'))


class _BoundExecution:
    def __init__(self, execution, budget, cancel):
        self.execution, self.budget, self.cancel = execution, budget, cancel
        self.result = None

    async def execute(self, request):
        if cancelled(self.cancel):
            raise ValueError('cancelled')
        caps = {key: min(request.budget[key], self.budget[key]) for key in EXECUTION_LIMITS}
        # Existing RunnerPort charges public web_calls against local_calls.
        # Keep either interpretation below both host allowances.
        caps['web_calls'] = min(caps['web_calls'], caps['local_calls'])
        request = replace(request, workflow_id=self.budget['task_ref'], budget=caps)
        self.result = await self.execution.execute(request)
        return self.result


class OpenRouterWebProvider:
    name = 'openrouter_web'

    def __init__(self, execution):
        self.execution = execution

    async def search(self, query, scope, freshness, budget, *, cancel) -> CapabilityResult:
        if cancelled(cancel):
            return failure(self.name, 'cancelled', 'partial')
        if self.execution is None:
            return failure(self.name, 'execution_unconfigured')
        port = None
        try:
            domains = public_scope(scope)
            if (any(type(budget.get(key)) is not int or budget[key] <= 0 for key in EXECUTION_LIMITS)
                    or any(not isinstance(budget.get(key), str) or not budget[key].strip()
                           for key in ('owner_ref', 'task_ref'))):
                return failure(self.name, 'execution_budget_or_binding_required')
            port = _BoundExecution(self.execution, budget, cancel)
            adapter = WebAdapter(port)
            response = await adapter.research(str(uuid4()),
                {'question': query, 'mode': 'lookup', 'allowed_domains': list(domains)})
            raw = port.result
            usage = tuple(response.get('usage_refs', ()))
            if raw is not None and (raw.status == 'needs_authorization' or
                    any(code in AUTH_CODES for code in raw.errors if isinstance(code, str))):
                return failure(self.name, 'needs_authorization', 'needs_authorization', usage_refs=usage)
            errors = response.get('errors', ())
            if response.get('status') == 'failed':
                return failure(self.name, 'execution_failed', usage_refs=usage)
            # WebAdapter's research-claim gaps do not describe candidate discovery.
            codes = [code for code in response.get('coverage', {}).get('gaps', ())
                     if code not in CLAIM_GAPS]
            gaps = tuple({'provider': self.name, 'code': code} for code in codes)
            if errors:
                gaps += ({'provider': self.name, 'code': 'execution_partial_failure'},)
            elif raw is not None and raw.status == 'partial' and not gaps:
                gaps += ({'provider': self.name, 'code': 'execution_partial'},)
            snippets = {row.get('url'): row.get('snippet', '') for row in raw.sources
                        if isinstance(row, Mapping)} if raw is not None else {}
            stamp = retrieved_now()
            rows = [dict(url=row['url'], title=row.get('title'),
                         snippet=snippets.get(row['url'], ''), retrieved_at=stamp)
                    for row in response.get('sources', ())]
            # An annotation-free model answer is not proof of an empty search.
            return candidate_result(self.name, rows, domains, gaps=gaps,
                                    usage_refs=usage, freshness=freshness)
        except Exception as error:
            usage = tuple(getattr(port.result, 'usage_refs', ())) if port is not None else ()
            if cancelled(cancel):
                return failure(self.name, 'cancelled', 'partial', usage_refs=usage)
            auth = authorization_error(error)
            return failure(self.name, 'needs_authorization' if auth else 'execution_failed',
                           'needs_authorization' if auth else 'unavailable', usage_refs=usage)
