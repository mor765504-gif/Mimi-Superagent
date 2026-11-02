"""Staged P7 ports and Core-hosted persistence; no API or database opener.

The host supplies authorization, its single-writer connection/transaction scope,
and acquired materials. Never instantiate this service in an MCP worker with a DB.
"""
import copy
import hashlib
import json
from dataclasses import dataclass, field
from typing import Protocol
from urllib.parse import urlsplit

from assisthub_core.travel.contracts import require
from .promotions import Material, ImportContext, extract_promotion, redact, validate_candidate, located_terms, TERM_FIELDS, HOSTS


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


@dataclass(frozen=True)
class ExecutionRequest:
    task_kind: str
    input: dict
    budget: dict


@dataclass(frozen=True)
class ExecutionResult:
    status: str  # ok / partial / unknown / failed
    payload: dict = field(default_factory=dict)
    evidence: tuple = ()
    usage_refs: tuple = ()
    diagnostics: tuple[str, ...] = ()


class Executor(Protocol):
    def execute(self, request: ExecutionRequest) -> ExecutionResult: ...


@dataclass(frozen=True)
class Flags:
    extract: bool = False
    find: bool = False


@dataclass(frozen=True)
class IntegrationReadiness:
    mcp_schema: bool = False
    ingress_mapping: bool = False
    core_authorize: bool = False
    skill_docs: bool = False

    @property
    def ready(self):
        return all((self.mcp_schema, self.ingress_mapping, self.core_authorize, self.skill_docs))


FIELDS = TERM_FIELDS
# Every advertised term is nullable. Model output supplies only located claims;
# the existing extractor verifies spans and never promotes these into rules.
EXTRACTION_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['fields'],
    'properties': {'fields': {
        'type': 'object', 'additionalProperties': False, 'required': list(FIELDS),
        'properties': {name: {
            'type': ['object', 'null'], 'additionalProperties': False,
            'required': ['value', 'start', 'end', 'excerpt'],
            'properties': {'value': {'type': 'string'}, 'start': {'type': 'integer'},
                           'end': {'type': 'integer'}, 'excerpt': {'type': 'string'}}}
            for name in FIELDS}}}}


def make_execution_port(**kwargs):
    """Host-acquired text extraction only; discovery has no trusted P3 bridge."""
    from adapters.intelligence.ports import make_port
    return make_port('flight_compare', **kwargs)


PUBLIC_FIELDS = ('origin_airports', 'destination_airports', 'outbound_dates',
                 'return_dates', 'adults', 'children_ages', 'infants', 'cabin',
                 'market', 'preferred_currency', 'sales_channel')


def execute(executor, request):
    if executor is None:
        return ExecutionResult('unknown')
    try:
        result = executor.execute(request)
        require(isinstance(result, ExecutionResult) and result.status in
                ('ok', 'partial', 'unknown', 'failed'), 'invalid_execution_result')
        require(isinstance(result.payload, dict), 'invalid_execution_payload')
        for refs in (result.evidence, result.usage_refs):
            require(isinstance(refs, (list, tuple)) and len(refs) <= 20 and
                    all(isinstance(ref, str) and 0 < len(ref) <= 256 for ref in refs), 'invalid_execution_refs')
        require(isinstance(result.diagnostics, tuple) and all(isinstance(x, str) for x in result.diagnostics),
                'invalid_execution_diagnostics')
        return result
    except Exception:
        return ExecutionResult('failed')  # do not expose exception text/secrets


def extract(material, context, executor=None, flags=Flags()):
    require(isinstance(material.material_ref, str) and bool(material.material_ref), 'promotion_evidence_required')
    # Input is already acquired; URL fetching and image reading belong to host.
    require(material.kind in ('text', 'forwarded_message'), 'acquired_text_required')
    require(isinstance(material.content, str) and len(material.content) <= 12000, 'invalid_material')
    text = redact(material.content)
    candidate = validate_candidate(extract_promotion(Material(material.material_ref, 'text', text), context))
    candidate.update(source_ref=material.material_ref, source_text=text, observed_at=context.now.isoformat(), material_version=hashlib.sha256(text.encode()).hexdigest(), fields={k: None for k in FIELDS},
                     claims={}, field_evidence={}, unknowns=list(FIELDS), usage_refs=[], execution_evidence=[],
                     execution_status='not_requested', execution_diagnostics=[])
    if candidate['extracted_rules'] or not flags.extract:
        return candidate
    result = execute(executor, ExecutionRequest('source_extract', {'text': text, 'fields': list(FIELDS)},
                                               {'model_calls': 1, 'output_tokens': 4096, 'tool_calls': 0}))
    candidate.update(execution_status=result.status, usage_refs=list(result.usage_refs),
                     execution_evidence=list(result.evidence), execution_diagnostics=list(result.diagnostics))
    if result.status not in ('ok', 'partial'):
        return candidate
    claims = result.payload.get('fields', {})
    if not isinstance(claims, dict):
        return candidate
    # Store only supported claims with bounded primitive values. Never retain
    # arbitrary model payload; validation recomputes fields at persistence time.
    sanitized = {}
    for name in FIELDS:
        c = claims.get(name)
        if isinstance(c, dict) and set(c) == {'value', 'start', 'end', 'excerpt'}:
            if (isinstance(c['value'], str) and len(c['value']) <= 240 and
                    isinstance(c['excerpt'], str) and len(c['excerpt']) <= 500 and
                    type(c['start']) is int and type(c['end']) is int):
                sanitized[name] = copy.deepcopy(c)
    fields, evidence = located_terms(text, sanitized)
    candidate.update(claims=sanitized, fields=fields, field_evidence=evidence,
                     unknowns=[k for k, v in fields.items() if v is None])
    if evidence:
        candidate['kind'] = 'promotion'
    # These are term candidates only; model terms never enter priceable rules.
    return validate_candidate(candidate)


@dataclass(frozen=True)
class PublicSource:
    """Host/P3-validated public locator, never constructed from model JSON here."""
    url: str
    channel: str
    status: str


def public_sources(payload):
    sources = payload.get('sources', ())
    if not isinstance(sources, (tuple, list)):
        return []
    output = []
    for source in sources[:5]:
        if not isinstance(source, PublicSource):
            continue
        try:
            url = urlsplit(source.url)
            if (url.scheme != 'https' or url.hostname not in HOSTS or url.username or url.password
                    or url.port not in (None, 443) or url.query or url.fragment or len(source.url) > 500
                    or any(c.isspace() or ord(c) < 32 for c in source.url)):
                continue
        except (ValueError, TypeError, AttributeError):
            continue
        if source.channel not in ('web', 'app') or source.status not in (
                'success', 'no_inventory', 'timeout', 'rate_limited', 'login_required',
                'challenge_required', 'access_unavailable', 'parse_error', 'unsupported', 'budget_exhausted'):
            continue
        output.append({'url': source.url, 'channel': source.channel, 'status': source.status})
    return output


class PromotionFinder(Protocol):
    """MCP uses a Core remote facade implementing this port, never a DB.

    Facade.find must perform authenticated Core dispatch. Only Core instantiates
    PromotionService; adapters must not supply their own authorization callbacks.
    """
    flags: Flags
    readiness: IntegrationReadiness

    def find(self, args: dict) -> dict: ...


def public_import_result(result):
    # Structured advertised terms are not quotes or eligibility confirmations.
    fields = result.get('fields', {})
    terms = {k: fields[k] for k in ('market', 'currency', 'sales_channel', 'valid_from', 'valid_to',
                                  'minimum_spend', 'fixed_discount', 'percent_discount', 'cap')
             if fields.get(k) is not None}
    return {k: result[k] for k in ('status', 'kind', 'applied', 'stored', 'missing_conditions', 'unknowns', 'execution_status') if k in result} | {
        'candidate_terms': terms, 'amount_unit': 'minor_units', 'percent_unit': 'percent',
        'eligibility': 'unknown', 'candidate_rule_count': len(result.get('extracted_rules', [])),
        'candidate_rules': [{k: rule[k] for k in ('currency', 'amount_minor', 'max_discount_minor',
                            'minimum_spend_minor', 'eligibility_status', 'source_expiry_date') if k in rule}
                            for rule in result.get('extracted_rules', [])[:5]]}


@dataclass(frozen=True)
class TrustedRequest:
    """Created by Core ingress authorization, never deserialized from tool args."""
    owner: str
    comparison_id: str
    request_key: str
    revision: int
    query: str = ''


class PromotionRepository:
    """Only callable within the host Core writer transaction."""
    def __init__(self, connection):
        self.conn = connection

    def comparison(self, trusted):
        require(self.conn.in_transaction, 'core_transaction_required')
        row = self.conn.execute('SELECT query_json, revision FROM travel_comparisons WHERE id=? AND owner=?',
                                (trusted.comparison_id, trusted.owner)).fetchone()
        require(row is not None, 'comparison_unavailable')
        return json.loads(row[0]), row[1]

    def prepare(self, trusted):
        query, revision = self.comparison(trusted)
        require(isinstance(trusted.request_key, str) and 0 < len(trusted.request_key) <= 256, 'request_key_required')
        require(isinstance(trusted.query, str) and len(trusted.query) <= 500, 'invalid_query')
        binding = canonical([trusted.comparison_id, trusted.revision, trusted.query])
        row = self.conn.execute('SELECT binding, result_json FROM p7_requests WHERE owner=? AND request_key=?',
                                (trusted.owner, trusted.request_key)).fetchone()
        if row:
            require(row[0] == binding, 'request_key_conflict')
            return None, json.loads(row[1]) if row[1] else {'status': 'unknown', 'gaps': ['request_in_progress']}
        require(revision == trusted.revision, 'comparison_revision_changed')
        self.conn.execute('INSERT INTO p7_requests VALUES (?,?,?,NULL)', (trusted.owner, trusted.request_key, binding))
        return {k: copy.deepcopy(query[k]) for k in PUBLIC_FIELDS if k in query}, None

    def finish(self, trusted, candidates, result):
        _, revision = self.comparison(trusted)
        require(revision == trusted.revision, 'comparison_revision_changed')
        row = self.conn.execute('SELECT binding,result_json FROM p7_requests WHERE owner=? AND request_key=?',
                                (trusted.owner, trusted.request_key)).fetchone()
        require(row and row[0] == canonical([trusted.comparison_id, trusted.revision, trusted.query]), 'request_unavailable')
        if row[1]:
            return json.loads(row[1])
        for candidate in candidates:
            validate_candidate(candidate)
            encoded = canonical(candidate)
            digest = hashlib.sha256(canonical([candidate['material_version'], candidate['fields'],
                [{k: v for k, v in rule.items() if k != 'observed_at'}
                 for rule in candidate['extracted_rules']]]).encode()).hexdigest()
            self.conn.execute('INSERT OR IGNORE INTO p7_candidates VALUES (?,?,?,?,?)',
                              (trusted.owner, trusted.comparison_id, candidate['source_ref'], digest, encoded))
        self.conn.execute('UPDATE p7_requests SET result_json=? WHERE owner=? AND request_key=?',
                          (canonical(result), trusted.owner, trusted.request_key))
        return result


class PromotionService:
    """Staged Core host. Authorization is rechecked even for cached requests.

    transaction() must yield the Core-owned connection under its writer lock.
    authorize(args) must bind ingress identity, operation, arguments and revision.
    Research returns acquired Material objects in payload['materials']; the future
    P3 host must validate URLs/access and provenance before producing these objects.
    """
    def __init__(self, transaction, authorize, executor, context, flags=Flags(), readiness=IntegrationReadiness()):
        self.transaction, self.authorize, self.executor = transaction, authorize, executor
        self.context, self.flags, self.readiness = context, flags, readiness

    def find(self, args):
        require(self.flags.find and self.readiness.ready, 'promotion_discovery_disabled')
        require(isinstance(args, dict) and set(args) <= {'comparison_id', 'query', 'request_key'}, 'invalid_arguments')
        trusted = self.authorize(copy.deepcopy(args))
        require(isinstance(trusted, TrustedRequest), 'trusted_ingress_required')
        require(args.get('comparison_id') == trusted.comparison_id and
                args.get('request_key') == trusted.request_key and args.get('query', '') == trusted.query,
                'trusted_arguments_mismatch')
        with self.transaction() as conn:
            public_query, cached = PromotionRepository(conn).prepare(trusted)
        if cached is not None:
            return public_result(cached)
        candidates, stored = discover_candidates(public_query, self.executor, self.context, self.flags)
        with self.transaction() as conn:
            saved = PromotionRepository(conn).finish(trusted, candidates, stored)
        return public_result(saved)


def public_result(result):
    return {key: result[key] for key in ('status', 'candidate_count', 'checked_materials', 'checked_channels', 'sources', 'gaps', 'applied', 'eligibility') if key in result}


def discover_candidates(public_query, executor, context, flags):
    # Free-form query is bound for idempotency but never forwarded to a model:
    # it cannot override confirmed trip constraints or leak private text.
    result = execute(executor, ExecutionRequest('public_research', {'trip': public_query},
                                                    {'model_calls': 1, 'tool_calls': 4, 'output_tokens': 4096}))
    candidates, gaps = [], []
    if executor is None:
        gaps.append('promotion_discovery_bridge_unavailable')
    materials = result.payload.get('materials', []) if result.status in ('ok', 'partial') else []
    if not isinstance(materials, (list, tuple)):
        materials = []
        gaps.append('invalid_materials')
    if len(materials) > 5:
        gaps.append('material_budget_exhausted')
    for material in materials[:5]:
        try:
            require(isinstance(material, Material), 'untrusted_material')
            candidates.append(extract(material, context, executor, flags))
        except (ValueError, TypeError, AttributeError):
            gaps.append('material_unavailable')
    if not candidates:
        gaps.append('coverage_unknown')
    if any(c['execution_status'] in ('unknown', 'failed', 'partial') for c in candidates):
        gaps.append('extraction_incomplete')
    if any(c['kind'] == 'unparsed_material' for c in candidates):
        gaps.append('terms_unknown')
    sources = public_sources(result.payload)
    channels = sorted({source['channel'] for source in sources})
    if not sources:
        gaps.append('public_source_coverage_unknown')
    if any(source['status'] != 'success' for source in sources):
        gaps.append('source_coverage_incomplete')
    status = result.status
    if status == 'ok' and gaps:
        status = 'partial' if candidates else 'unknown'
    public = {'checked_channels': channels, 'sources': sources, 'status': status,
              'candidate_count': len(candidates), 'checked_materials': min(len(materials), 5),
              'gaps': gaps, 'applied': False, 'eligibility': 'unknown'}
    stored = dict(public,
        execution_diagnostics=list(result.diagnostics) + [d for c in candidates for d in c['execution_diagnostics']],
        usage_refs=list(dict.fromkeys(list(result.usage_refs) +
            [ref for candidate in candidates for ref in candidate['usage_refs']])),
        evidence=list(dict.fromkeys(list(result.evidence) +
            [ref for candidate in candidates for ref in candidate['execution_evidence']])))
    return candidates, stored


def ingress_key(request_key, revision):
    """Opaque gateway envelope; Core authenticates both fields against ingress."""
    require(isinstance(request_key, str) and bool(request_key) and type(revision) is int and revision > 0,
            'trusted_ingress_required')
    return canonical({'key': request_key, 'revision': revision})


class RemotePromotionFinder:
    """Worker CoreClient facade, with no Store or caller-selected identity.

    The revision envelope is not authority: Core validates its exact binding
    against authenticated ingress before any external execution.
    """
    def __init__(self, client, executor=None, *, flags=Flags(), context=None):
        self.client, self.executor, self.flags = client, executor, flags
        self.context = context
        self.readiness = IntegrationReadiness(True, True, True, True)

    def find(self, args):
        require(self.flags.find, 'promotion_discovery_disabled')
        require(isinstance(args, dict) and set(args) <= {'comparison_id', 'query', 'request_key'},
                'invalid_arguments')
        try:
            envelope = json.loads(args['request_key'])
            require(isinstance(envelope, dict) and set(envelope) == {'key', 'revision'}, 'trusted_ingress_required')
            ingress_key(envelope['key'], envelope['revision'])
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError('trusted_ingress_required') from exc
        common = dict(args, request_key=envelope['key'], expected_revision=envelope['revision'])
        prepared = self.client.promotions('prepare', common)
        if not prepared['prepared']:
            return public_result(prepared['result'])
        from datetime import datetime, timezone
        context = self.context or ImportContext(datetime.now(timezone.utc))
        candidates, result = discover_candidates(prepared['trip'], self.executor, context, self.flags)
        # Never retry an unknown finish effect. A repeated prepare returns the
        # receipt or request_in_progress and does not execute a second time.
        return public_result(self.client.promotions('finish', dict(common, candidates=candidates, result=result)))
