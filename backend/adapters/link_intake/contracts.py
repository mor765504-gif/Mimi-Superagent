"""L foundation contracts. Resolution describes candidates, never material bytes."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import re
from urllib.parse import urlsplit, parse_qsl, unquote
from adapters.capability_contracts.models import Contract, ContractError, require, timestamp, thaw, freeze, json_value, CAPABILITY_STATUSES, MaterialRef

SHARE_TTL_SECONDS = 24 * 60 * 60
LINK_TTL_SECONDS = 60 * 60
KINDS = frozenset(('document', 'image', 'audio', 'video', 'text', 'conversation', 'web'))
SECRET_QUERY = re.compile(r'(token|secret|password|passwd|credential|signature|authorization|api.?key|cookie|session)', re.I)

def bounded_text(value, name, nullable=False):
    require((value is None and nullable) or (isinstance(value, str) and 0 < len(value) <= 4096
            and value == value.strip() and not any(ord(c) < 32 for c in value)), name + '_invalid')

def instant(value):
    timestamp(value, 'timestamp', nullable=False)
    return datetime.fromisoformat(value.replace('Z', '+00:00'))

def safe_url(value, *, ephemeral=False):
    bounded_text(value, 'url')
    try:
        parsed = urlsplit(value)
        port = parsed.port
        require(parsed.scheme in ('https','http') and bool(parsed.hostname)
                and parsed.username is None and parsed.password is None
                and not parsed.fragment and '\\' not in value
                and port in (None,80,443), 'unsafe_url')
        require(not any(ord(c) < 32 or c.isspace() for c in unquote(value)), 'unsafe_url')
        # Signed URLs are host-local only. They never appear in LinkResolution.
        if not ephemeral:
            require(not any(SECRET_QUERY.search(k) for k,v in parse_qsl(parsed.query)), 'credential_url')
        return parsed
    except (ValueError, UnicodeError) as exc:
        raise ContractError('unsafe_url') from exc

@dataclass(frozen=True)
class Candidate(Contract):
    candidate_id: str
    kind: str
    mime: str
    original_name: str | None
    locator: str
    expires_at: str
    def validate(self):
        bounded_text(self.candidate_id,'candidate_id')
        require(re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',self.candidate_id) is not None,'candidate_id_invalid')
        require(isinstance(self.kind,str) and self.kind in KINDS,'kind_invalid')
        require(isinstance(self.mime,str) and re.fullmatch(r'[a-z0-9.+-]+/[a-z0-9.+-]+',self.mime) is not None,'mime_invalid')
        bounded_text(self.original_name,'original_name',True)
        if self.original_name is not None:
            require(not any(c in self.original_name for c in ('/','\\')),'original_name_invalid')
        require(isinstance(self.locator,str) and re.fullmatch(r'locator:[a-zA-Z0-9_-]{1,128}',self.locator) is not None,'opaque_locator_required')
        instant(self.expires_at)

@dataclass(frozen=True)
class LinkResolution(Contract):
    source: str
    source_id: str
    canonical_url: str
    kind: str
    title: str | None
    author: str | None
    published_at: str | None
    access: str
    resolved_at: str
    expires_at: str
    candidates: tuple
    def validate(self):
        require(isinstance(self.source,str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}',self.source) is not None,'source_invalid')
        bounded_text(self.source_id,'source_id'); safe_url(self.canonical_url)
        require(isinstance(self.kind,str) and self.kind in KINDS,'kind_invalid')
        bounded_text(self.title,'title',True); bounded_text(self.author,'author',True)
        timestamp(self.published_at,'published_at')
        require(isinstance(self.access,str) and self.access in ('public','private'),'access_explicit_required')
        start,end=instant(self.resolved_at),instant(self.expires_at)
        require(start < end and (end-start).total_seconds() <= SHARE_TTL_SECONDS,'resolution_expiry_invalid')
        require(isinstance(self.candidates,(tuple,list)) and 1 <= len(self.candidates) <= 64,'candidates_invalid')
        ids=set()
        for candidate in self.candidates:
            require(isinstance(candidate,Candidate),'candidate_contract_required'); candidate.validate()
            require(candidate.candidate_id not in ids,'duplicate_candidate'); ids.add(candidate.candidate_id)
            require(start < instant(candidate.expires_at) <= end,'candidate_expiry_invalid')
    @classmethod
    def from_dict(cls,payload):
        require(isinstance(payload,Mapping) and set(payload)==set(cls.__dataclass_fields__),'resolution_fields_mismatch')
        values=dict(payload)
        require(isinstance(values['candidates'],(list,tuple)),'candidates_invalid')
        values['candidates']=tuple(Candidate.from_dict(row) for row in values['candidates'])
        return cls(**values)

@dataclass(frozen=True)
class Receipt:
    """Separate phase receipt; original is never replaced by derived outputs."""
    phase: str
    status: str
    result: object = None
    original: object = None
    reason: str | None = None
    def __post_init__(self):
        require(self.phase in ('resolve','fetch','adopt','derive','publish'),'receipt_phase_invalid')
        require(self.status in CAPABILITY_STATUSES,'receipt_status_invalid')
        require(self.original is None or isinstance(self.original,MaterialRef),'receipt_original_invalid')
        bounded_text(self.reason,'receipt_reason',True)
        json_value(self.result)
        object.__setattr__(self,'result',freeze(self.result))
    def to_dict(self):
        return dict(phase=self.phase,status=self.status,result=thaw(self.result),
                    original=thaw(self.original),reason=self.reason)
