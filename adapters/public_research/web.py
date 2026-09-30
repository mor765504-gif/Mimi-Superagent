from .contracts import ExecutionRequest
from .evidence import normalize, public_url, source


RESEARCH_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'properties': {
        'claims': {'type': 'array', 'items': {
            'type': 'object', 'additionalProperties': False,
            'properties': {'claim': {'type': 'string'},
                           'source_ids': {'type': 'array', 'items': {'type': 'string'}},
                           'qualification': {'type': 'string', 'enum': ['observed', 'reported', 'inferred', 'unresolved']}},
            'required': ['claim', 'source_ids', 'qualification']}},
        'conflicts': {'type': 'array', 'items': {'type': 'string'}}},
    'required': ['claims', 'conflicts']}


def public_arguments(arguments):
    if not isinstance(arguments, dict) or set(arguments) - {"question", "mode", "language_policy", "allowed_domains"}:
        raise ValueError("invalid_public_arguments")
    q = arguments.get("question")
    if not isinstance(q, str) or not 0 < len(q.strip()) <= 8000:
        raise ValueError("question_required")
    mode = arguments.get("mode", "lookup")
    language = arguments.get("language_policy", "preserve_query")
    if mode not in ("lookup", "research") or not isinstance(language, str) or len(language) > 128:
        raise ValueError("invalid_research_policy")
    domains = arguments.get("allowed_domains", [])
    if not isinstance(domains, list) or len(domains) > 20:
        raise ValueError("invalid_domains")
    normalized = []
    for d in domains:
        if not isinstance(d, str) or any(c in d for c in "/:@?# ") or not public_url("https://" + d):
            raise ValueError("invalid_domain")
        normalized.append(d.lower().rstrip("."))
    return dict(question=q, mode=mode, language_policy=language, allowed_domains=normalized)


class WebAdapter:
    def __init__(self, execution, public_text=None):
        self.execution, self.public_text = execution, public_text

    async def research(self, execution_id, arguments):
        args = public_arguments(arguments)
        capabilities = {'web_search': {'availability': 'unavailable', 'reason': 'web_search_unavailable'}}
        if self.execution is None:
            return {'execution_id': execution_id, 'status': 'unknown',
                    'availability': 'unavailable', 'reason': 'web_search_unavailable',
                    'capabilities': capabilities,
                    'claims': [], 'sources': [], 'conflicts': [],
                    'coverage': {'gaps': ['web_search_unavailable'], 'exhaustive': False},
                    'unknowns': ['web_search_unavailable'], 'errors': [], 'usage_refs': []}
        deep = args["mode"] == "research"
        request = ExecutionRequest(execution_id, execution_id, "public_research", "public_research", args,
                                   output_schema=RESEARCH_SCHEMA,
                                   budget={"model_requests": 8 if deep else 3, "web_calls": 12 if deep else 4,
                                           "local_calls": 16 if deep else 4, "output_tokens": 8192 if deep else 4096})
        result = await self.execution.execute(request)
        if result.execution_id != execution_id:
            raise ValueError("execution_mismatch")
        try:
            normalized = normalize(result, args["allowed_domains"])
            normalized['capabilities'] = capabilities
            if 'web_search_unavailable' in normalized['coverage']['gaps'] + normalized['errors']:
                normalized.update(availability='unavailable', reason='web_search_unavailable')
            return normalized
        except (ValueError, TypeError, KeyError):
            # Preserve usage for a malformed semantic response without promoting it.
            return {"execution_id": execution_id, "status": "unknown", "claims": [], "sources": [],
                    'capabilities': capabilities,
                    "coverage": {"gaps": ["invalid_evidence_shape"], "exhaustive": False},
                    "unknowns": ["invalid_evidence_shape"], "usage_refs": list(result.usage_refs)}

    async def fetch_public_text(self, url):
        # Port must enforce DNS/redirect policy and byte/time bounds before network IO.
        if not public_url(url):
            raise ValueError("public_url_required")
        if self.public_text is None:
            return {"status": "unknown", "coverage_gaps": ["fetch_port_unconfigured"]}
        page = await self.public_text.fetch_public_text(url, max_bytes=200000, timeout_s=15)
        if not public_url(page["url"]) or len(page["text"].encode()) > 200000:
            raise ValueError("invalid_public_page")
        return {"status": "ok", "text": page["text"], "source": source(page["url"], "fetched_page", "body", excerpt=page["text"])}
