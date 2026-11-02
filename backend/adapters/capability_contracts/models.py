"""Versioned, immutable data contracts; no I/O or persistence."""
from dataclasses import dataclass, fields
from datetime import datetime
from collections.abc import Mapping
from types import MappingProxyType
import math
import re

PROTOCOL_VERSION = 'capability/v1'
protocol_version = PROTOCOL_VERSION
CAPABILITY_STATUSES = frozenset(('ok', 'partial', 'empty', 'unavailable',
    'needs_authorization', 'running', 'failed', 'unknown'))
JOB_STATES = frozenset(('accepted', 'running', 'succeeded', 'failed', 'cancelled', 'unknown'))
EVIDENCE_KINDS = frozenset(('original', 'web_snapshot', 'transcript_raw',
    'transcript_clean', 'translation', 'summary', 'ocr', 'derived'))
LOCATOR_KINDS = frozenset(('page', 'paragraph', 'time_range', 'bbox', 'table_cell', 'dom_path'))
HOST_BINDING_FIELDS = frozenset(('owner', 'owner_id', 'owner_ref', 'chat', 'chat_id',
    'task_ref', 'credential_ref', 'budget', 'permissions', 'permission',
    'account_ref', 'request_key', 'authorization', 'auth_scope', 'paid_budget'))


class ContractError(ValueError):
    """Payload does not satisfy capability/v1."""


def require(condition, message):
    if not condition:
        raise ContractError(message)


def text(value, name, *, nullable=True):
    require((value is None and nullable) or
            (isinstance(value, str) and bool(value.strip())), name + ' must be nonblank text or null')


def timestamp(value, name, *, nullable=True):
    if value is None and nullable:
        return
    text(value, name, nullable=False)
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ContractError(name + ' must be ISO-8601') from exc
    require(parsed.utcoffset() is not None, name + ' must include timezone')


def sequence(value, name):
    require(isinstance(value, (list, tuple)), name + ' must be an array')


def json_value(value):
    if isinstance(value, Contract):
        value.validate()
        return
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        require(math.isfinite(value), 'nonfinite JSON number')
    elif isinstance(value, Mapping):
        for key, child in value.items():
            require(isinstance(key, str), 'JSON keys must be strings')
            json_value(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            json_value(child)
    else:
        raise ContractError('value is not JSON-compatible')


def freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze(child) for key, child in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(child) for child in value)
    return value


def thaw(value):
    if isinstance(value, Contract):
        return value.to_dict()
    if isinstance(value, Mapping):
        return {key: thaw(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [thaw(child) for child in value]
    return value


def strip_model_supplied_bindings(payload):
    """Recursively remove host bindings; never mutate or authorize input.

    Run on model JSON BEFORE adding authenticated host bindings. from_dict is
    exclusively for trusted adapter/host payloads, not an authentication gate.
    """
    json_value(payload)
    if isinstance(payload, Mapping):
        return {key: strip_model_supplied_bindings(child) for key, child in payload.items()
                if key not in HOST_BINDING_FIELDS}
    if isinstance(payload, (tuple, list)):
        return [strip_model_supplied_bindings(child) for child in payload]
    return payload


def locator(value):
    if value is None:
        return
    require(isinstance(value, Mapping), 'locator must be an object or null')
    kind = value.get('kind')
    require(isinstance(kind, str) and kind in LOCATOR_KINDS, 'undeclared locator kind')
    shapes = {'page': ('page',), 'paragraph': ('paragraph',),
              'time_range': ('start_s', 'end_s'), 'bbox': ('x', 'y', 'width', 'height'),
              'table_cell': ('table', 'row', 'column'), 'dom_path': ('path',)}
    require(set(value) == {'kind', *shapes[kind]}, 'locator fields mismatch')
    if kind == 'dom_path':
        text(value['path'], 'dom_path.path', nullable=False)
    elif kind in ('page', 'paragraph', 'table_cell'):
        for key in shapes[kind]:
            require(type(value[key]) is int and value[key] >= 1, 'locator indices must be positive integers')
    else:
        for key in shapes[kind]:
            require(type(value[key]) in (int, float) and math.isfinite(value[key]) and value[key] >= 0,
                    'locator coordinates must be finite nonnegative numbers')
        if kind == 'time_range':
            require(value['end_s'] > value['start_s'], 'time_range must have positive length')
        else:
            require(value['width'] > 0 and value['height'] > 0, 'bbox must have positive dimensions')


def references(values, name):
    sequence(values, name)
    for value in values:
        require(isinstance(value, (str, Mapping)), name + ' entries must be references')
        if isinstance(value, str):
            text(value, name, nullable=False)
        else:
            require(bool(value), name + ' reference must not be empty')
            json_value(value)


class Contract:
    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if not isinstance(value, Contract):
                json_value(value)
            object.__setattr__(self, field.name, freeze(value))
        self.validate()

    @classmethod
    def from_dict(cls, payload):
        require(isinstance(payload, Mapping), cls.__name__ + ' must be an object')
        json_value(payload)
        expected = {field.name for field in fields(cls)}
        require(set(payload) == expected, cls.__name__ + ' fields mismatch: ' +
                str(sorted(set(payload) ^ expected)))
        values = dict(payload)
        if cls is EvidenceItem:
            values['material_ref'] = MaterialRef.from_dict(values['material_ref'])
        elif cls is EvidencePack:
            sequence(values['items'], 'items')
            values['items'] = tuple(EvidenceItem.from_dict(item) for item in values['items'])
        return cls(**values)

    @classmethod
    def from_model_dict(cls, payload, *, host_bindings=None):
        cleaned = strip_model_supplied_bindings(payload)
        require(isinstance(cleaned, dict), 'model payload must be an object')
        if host_bindings is not None:
            require(isinstance(host_bindings, Mapping) and
                    set(host_bindings) <= HOST_BINDING_FIELDS, 'only host binding fields may be injected')
            cleaned.update(host_bindings)
        return cls.from_dict(cleaned)

    def to_dict(self):
        self.validate()
        return {field.name: thaw(getattr(self, field.name)) for field in fields(self)}


@dataclass(frozen=True)
class MaterialRef(Contract):
    source_ref: Mapping
    revision: str | None
    sha256: str
    mime: str
    original_name: str | None
    blob_ref: str
    fetched_at: str
    locators: tuple
    kind: str

    def validate(self):
        require(isinstance(self.source_ref, Mapping) and bool(self.source_ref), 'source_ref required')
        for name in ('revision', 'original_name'):
            text(getattr(self, name), name)
        for name in ('mime', 'blob_ref'):
            text(getattr(self, name), name, nullable=False)
        require(isinstance(self.sha256, str) and re.fullmatch(r'[0-9a-fA-F]{64}', self.sha256) is not None,
                'sha256 must be 64 hexadecimal characters')
        require(self.kind in ('original', 'web_snapshot'), 'material kind must be original or web_snapshot')
        timestamp(self.fetched_at, 'fetched_at', nullable=False)
        sequence(self.locators, 'locators')
        for value in self.locators:
            require(value is not None, 'unknown locators use an empty locators array')
            locator(value)


@dataclass(frozen=True)
class EvidenceItem(Contract):
    evidence_id: str
    material_ref: MaterialRef
    locator: Mapping | None
    excerpt: str | None
    evidence_kind: str
    language: str | None
    scope: str | None
    published_at: str | None
    effective_at: str | None
    retrieved_at: str | None
    derivation_refs: tuple

    def validate(self):
        text(self.evidence_id, 'evidence_id', nullable=False)
        require(isinstance(self.material_ref, MaterialRef), 'material_ref must be MaterialRef')
        self.material_ref.validate()
        locator(self.locator)
        require(isinstance(self.evidence_kind, str) and self.evidence_kind in EVIDENCE_KINDS,
                'unknown evidence_kind')
        if self.evidence_kind in ('original', 'web_snapshot'):
            require(self.evidence_kind == self.material_ref.kind,
                    'original and web_snapshot evidence must match material kind')
        for name in ('excerpt', 'language', 'scope'):
            text(getattr(self, name), name)
        for name in ('published_at', 'effective_at', 'retrieved_at'):
            timestamp(getattr(self, name), name)
        references(self.derivation_refs, 'derivation_refs')


@dataclass(frozen=True)
class EvidencePack(Contract):
    task_ref: str
    items: tuple
    conflicts: tuple
    missing_items: tuple
    coverage: Mapping
    as_of: str | None

    def validate(self):
        text(self.task_ref, 'task_ref', nullable=False)
        sequence(self.items, 'items')
        for item in self.items:
            require(isinstance(item, EvidenceItem), 'items must contain EvidenceItem')
            item.validate()
        sequence(self.conflicts, 'conflicts')
        sequence(self.missing_items, 'missing_items')
        require(isinstance(self.coverage, Mapping) and set(self.coverage) == {'status', 'scope'},
                'coverage must declare status and scope')
        text(self.coverage['scope'], 'coverage.scope', nullable=False)
        require(isinstance(self.coverage['status'], str) and self.coverage['status'] in ('complete', 'partial', 'unknown'), 'unknown coverage status')
        require(not self.missing_items or self.coverage['status'] != 'complete', 'missing items prevent complete')
        require(not self.conflicts or self.coverage['status'] != 'complete', 'unresolved conflicts prevent complete')
        timestamp(self.as_of, 'as_of')


@dataclass(frozen=True)
class CapabilityResult(Contract):
    status: str
    data: object
    evidence_refs: tuple
    gaps: tuple
    usage_refs: tuple
    job_ref: str | None

    def validate(self):
        require(isinstance(self.status, str) and self.status in CAPABILITY_STATUSES, 'unknown capability status')
        references(self.evidence_refs, 'evidence_refs')
        references(self.usage_refs, 'usage_refs')
        sequence(self.gaps, 'gaps')
        text(self.job_ref, 'job_ref')
        require(self.status != 'ok' or not self.gaps, 'ok cannot carry gaps; use partial')
        require(self.status != 'running' or self.job_ref is not None, 'running requires job_ref')
        require(self.status != 'empty' or (not self.gaps and self.data in (None, (), {})),
                'empty means covered and genuinely no results')


@dataclass(frozen=True)
class ProviderJob(Contract):
    task_ref: str
    attempt_id: str
    provider_job_id: str | None
    provider: str
    model: str | None
    state: str
    artifact_refs: tuple
    usage_refs: tuple

    def validate(self):
        for name in ('task_ref', 'attempt_id', 'provider'):
            text(getattr(self, name), name, nullable=False)
        for name in ('provider_job_id', 'model'):
            text(getattr(self, name), name)
        require(isinstance(self.state, str) and self.state in JOB_STATES, 'unknown provider state')
        references(self.artifact_refs, 'artifact_refs')
        references(self.usage_refs, 'usage_refs')


def may_resubmit(job):
    """None means host-confirmed not submitted, never a missing/lost receipt."""
    if job is None:
        return True
    require(isinstance(job, ProviderJob), 'job must be ProviderJob or None')
    job.validate()
    return job.state == 'failed'


@dataclass(frozen=True)
class SourceProfile(Contract):
    source_id: str
    authority: str | None
    jurisdiction: str | None
    campus: str | None
    topic: str | None
    official_urls: tuple
    language: str | None
    valid_from: str | None
    valid_to: str | None
    reviewed_at: str | None
    access_mode: str | None

    def validate(self):
        from urllib.parse import urlsplit
        text(self.source_id, 'source_id', nullable=False)
        for name in ('authority', 'jurisdiction', 'campus', 'topic', 'language', 'access_mode'):
            text(getattr(self, name), name)
        sequence(self.official_urls, 'official_urls')
        for url in self.official_urls:
            text(url, 'official_url', nullable=False)
            try:
                parsed = urlsplit(url)
                require(parsed.scheme in ('https', 'http') and bool(parsed.hostname) and
                        parsed.username is None and parsed.password is None, 'official URL must be credential-free HTTP(S)')
            except ValueError as exc:
                raise ContractError('invalid official URL') from exc
        for name in ('valid_from', 'valid_to', 'reviewed_at'):
            timestamp(getattr(self, name), name)
        if self.valid_from is not None and self.valid_to is not None:
            require(datetime.fromisoformat(self.valid_from.replace('Z', '+00:00')) <=
                    datetime.fromisoformat(self.valid_to.replace('Z', '+00:00')), 'valid_to precedes valid_from')


@dataclass(frozen=True)
class MemoryProjection(Contract):
    owner_ref: str
    scope: str
    revision: str | None
    facts: tuple
    source_refs: tuple
    validity: str | None

    def validate(self):
        for name in ('owner_ref', 'scope'):
            text(getattr(self, name), name, nullable=False)
        text(self.revision, 'revision')
        sequence(self.facts, 'facts')
        references(self.source_refs, 'source_refs')
        require(self.validity in (None, 'active', 'corrected', 'withdrawn', 'expired', 'unknown'),
                'unknown memory validity')


@dataclass(frozen=True)
class EngineeringRole(Contract):
    role: str
    model_id: str | None
    effort: str | None
    available: bool | None
    verified_at: str | None

    def validate(self):
        text(self.role, 'role', nullable=False)
        text(self.model_id, 'model_id')
        text(self.effort, 'effort')
        require(self.available is None or type(self.available) is bool, 'available must be bool or null')
        timestamp(self.verified_at, 'verified_at')
        require(self.available is not True or self.model_id is not None, 'available requires model_id')


def resolve_role(roles, wanted_role):
    text(wanted_role, 'wanted_role', nullable=False)
    matching = []
    for role in roles:
        require(isinstance(role, EngineeringRole), 'roles must contain EngineeringRole')
        role.validate()
        if role.role == wanted_role:
            matching.append(role)
    require(len(matching) <= 1, 'ambiguous engineering role')
    if not matching or matching[0].available is not True or matching[0].verified_at is None:
        return CapabilityResult('unavailable', None, (),
                                ('requested role is unavailable or unverified: ' + wanted_role,), (), None)
    return CapabilityResult('ok', matching[0].to_dict(), (), (), (), None)
