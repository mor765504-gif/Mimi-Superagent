"""Use the existing bounded HTML parser/transport, with auth status preserved."""
from adapters.capability_contracts import CapabilityResult
from adapters.web_search.transport import DuckDuckGoSearch, BODY_LIMIT, RESULT_LIMIT
from ._common import (authorization_error, cancelled, candidate_result, failure,
                      positive_budget, public_scope, retrieved_now, timeout_budget)


class _ObservedHTTP:
    def __init__(self, http, cancel):
        self.http, self.cancel = http, cancel
        self.authorization_needed = False

    async def post(self, url, **kwargs):
        if cancelled(self.cancel):
            raise ValueError('cancelled')
        try:
            response = await self.http.post(url, **kwargs)
        except Exception as error:
            self.authorization_needed = authorization_error(error)
            raise
        self.authorization_needed = response.status in (401, 403)
        return response


class DDGHTMLProvider:
    name = 'ddg_html'

    def __init__(self, http):
        self.http = http

    async def search(self, query, scope, freshness, budget, *, cancel) -> CapabilityResult:
        if cancelled(cancel):
            return failure(self.name, 'cancelled', 'partial')
        if self.http is None:
            return failure(self.name, 'transport_unconfigured')
        try:
            domains = public_scope(scope)
            maximum = positive_budget(budget, 'max_results', RESULT_LIMIT)
            max_bytes = positive_budget(budget, 'max_bytes', BODY_LIMIT)
            timeout = timeout_budget(budget)
            http = _ObservedHTTP(self.http, cancel)
            response = await DuckDuckGoSearch(http=http).search(query,
                allowed_domains=list(domains), max_results=maximum,
                timeout_s=timeout, max_bytes=max_bytes)
            if http.authorization_needed:
                return failure(self.name, 'needs_authorization', 'needs_authorization')
            codes = response.get('coverage_gaps', ())
            if response.get('status') != 'ok':
                return failure(self.name, codes[0] if codes else 'transport_failed')
            if not response['results'] and list(codes) == ['search_no_results']:
                return CapabilityResult('empty', None, (), (), (), None)
            stamp = retrieved_now()
            rows = [dict(row, retrieved_at=stamp) for row in response['results']]
            return candidate_result(self.name, rows, domains,
                gaps=tuple({'provider': self.name, 'code': code} for code in codes),
                freshness=freshness)
        except Exception as error:
            auth = authorization_error(error)
            return failure(self.name, 'needs_authorization' if auth else 'transport_failed',
                           'needs_authorization' if auth else 'unavailable')
