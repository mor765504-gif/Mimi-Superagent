"""Synthetic ports only; never construct a real network client."""
from adapters.capability_contracts import CapabilityResult
from adapters.public_research.contracts import ExecutionResult
from adapters.web_search.transport import HTTPResponse


STAMP = '2026-10-03T00:00:00+00:00'


def candidate(provider='fake', *, title='Synthetic result', snippet='Synthetic snippet'):
    return dict(url='https://example.org/result', title=title, snippet=snippet,
                provider=provider, retrieved_at=STAMP)


def result(status='ok', *, gaps=(), usage_refs=()):
    data = {'candidates': [candidate()], 'body_read': False} if status == 'ok' else None
    return CapabilityResult(status, data, (), gaps, usage_refs, None)


def host(providers=(), *, requests=3, cancel=None):
    return dict(owner_ref='synthetic-owner', task_ref='synthetic-task',
                scope={'access': 'public', 'allowed_domains': ['example.org']},
                budget=dict(provider_requests=requests, model_requests=2, web_calls=3,
                            local_calls=3, output_tokens=1024, timeout_s=10,
                            max_bytes=200000, max_results=5),
                credential_refs={}, providers=providers, cancel=cancel)


class FakeProvider:
    def __init__(self, name, response=None, *, error=None, after=None):
        self.name, self.response, self.error, self.after = name, response, error, after
        self.calls = []

    async def search(self, query, scope, freshness, budget, *, cancel):
        self.calls.append(dict(query=query, scope=scope, freshness=freshness,
                               budget=budget, cancel=cancel))
        if self.after:
            self.after()
        if self.error:
            raise self.error
        return self.response if self.response is not None else result()


class HTTPError(Exception):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__('synthetic HTTP failure')


class FakeExecution:
    def __init__(self, *, status='ok', errors=(), error=None, sources=None):
        self.status, self.errors, self.error = status, errors, error
        self.sources = sources if sources is not None else (
            dict(url='https://example.org/result', title='Synthetic title',
                 snippet='Synthetic snippet', source_id='synthetic-source'),)
        self.requests = []

    async def execute(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return ExecutionResult(request.execution_id, self.status,
            {'claims': [], 'conflicts': []}, self.sources, errors=self.errors,
            usage_refs=('synthetic-usage',))


class FakeHTTP:
    def __init__(self, status=200, body=None):
        self.status = status
        self.body = body if body is not None else b'''<div class="result">
          <a class="result__a" href="https://example.org/result">Synthetic title</a>
          <span class="result__snippet">Synthetic snippet</span></div>'''
        self.calls = []

    async def post(self, url, **kwargs):
        self.calls.append(dict(url=url, **kwargs))
        return HTTPResponse(self.status, {'content-type': 'text/html'}, self.body)
