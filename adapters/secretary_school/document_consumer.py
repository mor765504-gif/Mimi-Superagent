"""Host-injected Document -> School observation consumer.

Ports, not these DTOs, establish authority. No model-facing constructor, grant
cache, provider choice, file access, business command or native registration.
"""
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Protocol

from adapters.capability_contracts import CapabilityResult, EvidenceItem, MaterialRef
from adapters.multimodal.production import ProcessingBrokerAuthority, ProcessingHostContext
from adapters.multimodal.service import ProcessingAuthority, canonical, processing_binding
from adapters.share_intake.manual_selection import ManualSelection, select_manual_evidence
from assisthub_core import contracts as c
from .identity import SchoolObjectRef
from .provider import SchoolObservation, SchoolRead

CONSUMER_VERSION = 'school-document/1'


@dataclass(frozen=True)
class DocumentProcessingInvocation:
    """Trusted host injection for a PDF OCR aggregate's release, never dispatch.

    The producer owns exact child grants/page batches and existing job recovery.
    This leaf cannot open the currently disabled MCP PDF provider branch. The
    epoch must come from the producer's current real MM operation, not its grant.
    Native local parsing supplies None and needs no processing permission.
    """
    port: ProcessingBrokerAuthority
    envelope: dict
    context: ProcessingHostContext
    store_epoch: str
    grant_ttl_s: float = 600

    def begin(self, material, options):
        _require(type(self.context) is ProcessingHostContext)
        _require(type(self.port) is ProcessingBrokerAuthority)
        _require(material.mime.split(';')[0].strip().lower() == 'application/pdf')
        binding = processing_binding(self.context.to_dict(), material, 'parse_document',
            {'material_ref': material.to_dict(), 'options': dict(options)},
            self.context.attempt_id, self.store_epoch)
        return ProcessingAuthority(self.port, self.envelope, binding,
            grant_ttl_s=self.grant_ttl_s)


class B10DocumentEvidencePort:
    """Consume B10's actual typed selection; never infer School identity.

    Selection and purpose-specific authority are injected by the trusted host.
    No filename/excerpt produces a course, term, deadline or business decision.
    The same current selection is checked again at publication by the host gate.
    """
    def __init__(self, selection: ManualSelection, authority, *, coverage):
        self.selection, self.authority = selection, authority
        self.coverage = deepcopy(coverage)

    def bind_document(self, *, invocation_ref, released):
        _require(type(self.selection) is ManualSelection and
                 self.selection.evidence_status == released.result.status)
        selected = select_manual_evidence(self.selection, authority=self.authority)
        if selected.status != 'ok':
            raise PermissionError('current_manual_selection_required')
        data = selected.data
        _require(data['official'] is False and data['official_compliance'] is False)
        items = data['evidence_items']
        _require(canonical([e.to_dict() for e in items]) ==
                 canonical(released.result.to_dict()['data']['items']))
        return BoundDocumentEvidence(items, deepcopy(self.coverage), selected.gaps, self)


@dataclass(frozen=True)
class ReleasedDocument:
    """Trusted B05 port product; release_ref is not a serialized permission.

    B05 must fence the complete original, exact invocation/tool/options and
    independent MM-PROCESS/1 grant, including attempts/epochs and result release.
    A B10 manual selection must never upgrade an absent MM processing grant.
    """
    result: CapabilityResult
    release_ref: object


@dataclass(frozen=True)
class BoundDocumentEvidence:
    """B10 adapter product; typed items stay bound to the B05 output.

    The host adapter calls select_manual_evidence(selection, authority=...) with
    host-observed owner/task/selector/epoch/selection_revision and operation
    select_manual. B10 owns both fresh checks and its result interpretation.
    This leaf neither constructs that selection nor imports/reimplements Share.
    coverage has exactly status (complete/partial/unknown) and scope (str/None).
    Selection authorizes no persistent School import; B07 owns that final gate.
    """
    items: tuple[EvidenceItem, ...]
    coverage: dict
    gaps: tuple
    evidence_ref: object


@dataclass(frozen=True)
class PublicationResult:
    """B07 product after its final current School-purpose check and readback.

    status: released / needs_authorization / unavailable / unknown. A known
    receipt may survive denied output release; protected observations may not.
    """
    status: str
    receipt: dict | None = None


@dataclass(frozen=True)
class DocumentConsumeResult:
    read: SchoolRead
    receipt: dict | None = None
    usage_refs: tuple = ()
    job_ref: str | None = None
    unchanged: bool | None = None

    @property
    def status(self):
        return self.read.status

    @property
    def gaps(self):
        return self.read.gaps


class MMPort(Protocol):
    def read_document(self, *, invocation_ref, material_ref, options) -> ReleasedDocument: ...


class EvidencePort(Protocol):
    def bind_document(self, *, invocation_ref, released) -> BoundDocumentEvidence: ...


class SchoolPort(Protocol):
    """Trusted publication boundary, not an arbitrary Core ingest callback.

    Use make_document_envelope; recheck current independent MM release, B10
    selection and explicit School-observation purpose at commit/output release.
    Serialize/fence revocation against publication. Resolve pending/ambiguous
    submissions by the stable key/hash before issuing another write, also after
    restart. No grant/token persistence. Return released only after exact receipt
    AND source readback. Never route this observation to deadlines/admin/learning.
    Missing configuration refuses; no default grant or provider fallback.
    """
    def publish_current(self, *, invocation_ref, observation, gaps,
                        release_ref, evidence_ref) -> PublicationResult: ...


class DocumentObservationPort(Protocol):
    """ING-D006 host port. for_publication binds ephemeral B05/B10 handles.

    Its scoped result implements the two frozen check/submit signatures. Only
    sealed original intent is durable; these handles are never serialized.
    """
    def for_publication(self, *, observation, gaps, release_ref, evidence_ref): ...
    def check_document_import(self, selection, *, binding, event, credential) -> bool: ...
    def submit_document(self, observation, *, binding, event, credential, observed_at) -> dict: ...


def _require(condition):
    if not condition:
        raise ValueError('document_contract_invalid')


def _opaque(value):
    # DTO shape validation is not authentication. Only injected ports can verify
    # their opaque handles. JSON/model output can never supply such a handle.
    _require(value is not None and not isinstance(value,
        (Mapping, str, bytes, bytearray, bool, int, float, list, tuple, set, frozenset)))


def _gaps(values):
    _require(isinstance(values, (tuple, list)))
    _require(all(isinstance(v, str) and v.strip() for v in values))
    return tuple(sorted(set(values)))


def document_source_event_id(school_ref: SchoolObjectRef, material_ref: MaterialRef):
    """Content-bound protocol identity; never use SchoolRead.envelopes here.

    Full original and seven-dimensional native identity keep different uploads,
    versions and native int/string IDs separate. No invocation/usage/consent refs.
    """
    _require(type(school_ref) is SchoolObjectRef and type(material_ref) is MaterialRef)
    material_ref.validate()
    _require(material_ref.kind == 'original')
    identity = {'consumer_version': CONSUMER_VERSION, 'school_ref': school_ref.to_dict(),
                'material_ref': material_ref.to_dict()}
    return CONSUMER_VERSION + '/' + c.content_hash(identity).removeprefix('sha256:')


def _payload(observation, gaps):
    return {'school_observation': observation.to_dict(), 'coverage_gaps': list(_gaps(gaps))}


def make_document_envelope(observation: SchoolObservation, gaps, observed_at):
    """B07 uses this instead of generic SchoolObservation.to_envelope.

    A receipt proves observation storage, not blob adoption or an official fact.
    B05's material port must already establish canonical original availability.
    """
    _require(type(observation) is SchoolObservation and observation.category == 'document')
    _require(len(observation.material_refs) == 1)
    material = observation.material_refs[0]
    _require(observation.source_ref == material.to_dict()['source_ref'] and
             observation.revision == material.revision)
    _require(observation.data.get('official') is False and
             observation.data.get('official_compliance') is False and
             observation.data.get('consumer_version') == CONSUMER_VERSION)
    return c.make_envelope('manual', document_source_event_id(observation.ref, material),
        'school_observation', _payload(observation, gaps), observed_at)


def _receipt(value, observation, gaps):
    _require(isinstance(value, Mapping))
    receipt = deepcopy(dict(value))
    c.validate_receipt(receipt)
    _require(receipt['idempotency_key'] == c.idempotency_key('manual',
        document_source_event_id(observation.ref, observation.material_refs[0])))
    _require(receipt['content_hash'] == c.content_hash(_payload(observation, gaps)))
    _require(c._is_aware_iso(receipt['recorded_at']))
    _require(receipt['detail'] is None or isinstance(receipt['detail'], str))
    _require(receipt['status'] == 'rejected' or
        isinstance(receipt['receipt_id'], str) and bool(receipt['receipt_id'].strip()))
    _require(receipt['detail'] != 'stale_attempt')
    return receipt


def _no_content(status, gaps, *, capability=None, receipt=None):
    usage = capability.usage_refs if capability is not None else ()
    job = capability.job_ref if capability is not None else None
    original_gaps = capability.gaps if capability is not None else ()
    return DocumentConsumeResult(SchoolRead(status, gaps=_gaps((*original_gaps, *gaps)), job_ref=job),
        receipt, usage, job)


def _input(invocation, school, material, options):
    _opaque(invocation)
    _require(type(school) is SchoolObjectRef and type(material) is MaterialRef)
    material.validate()
    _require(material.kind == 'original')
    mime = material.mime.split(';')[0].strip().lower()
    _require(mime in ('application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document') or
        mime.startswith(('text/', 'image/')))
    _require(type(options) is dict and not set(options) - {'language'})
    language = options.get('language')
    _require(language is None or isinstance(language, str) and bool(language.strip()))


def _items(result, material):
    _require(isinstance(result.data, Mapping))
    _require(result.data.get('sha256_before') == material.sha256.lower() and
             result.data.get('sha256_after') == material.sha256.lower())
    raw = result.data.get('items')
    _require(isinstance(raw, (tuple, list)))
    items = tuple(EvidenceItem.from_dict(e) for e in raw)
    ids = tuple(e.evidence_id for e in items)
    _require(len(set(ids)) == len(ids) and tuple(result.evidence_refs) == ids)
    original = c.canonical_json(material.to_dict())
    for e in items:
        _require(c.canonical_json(e.material_ref.to_dict()) == original)
        _require(e.evidence_kind in ('derived', 'ocr') and material.blob_ref in e.derivation_refs)
    return items


def _observation(school, material, result, items, bound):
    _require(type(bound) is BoundDocumentEvidence)
    _opaque(bound.evidence_ref)
    _require(type(bound.items) is tuple and all(type(e) is EvidenceItem for e in bound.items))
    _require(c.canonical_json([e.to_dict() for e in bound.items]) ==
             c.canonical_json([e.to_dict() for e in items]))
    coverage = bound.coverage
    _require(isinstance(coverage, Mapping) and set(coverage) == {'status', 'scope'})
    _require(coverage['status'] in ('complete', 'partial', 'unknown'))
    _require(coverage['scope'] is None or
        isinstance(coverage['scope'], str) and bool(coverage['scope'].strip()))
    gaps = set(_gaps(result.gaps)) | set(_gaps(bound.gaps))
    if result.status != 'ok' or result.data.get('complete') is False:
        gaps.add('document_extraction_incomplete')
    if coverage['status'] != 'complete':
        gaps.add('document_coverage_' + coverage['status'])
    if coverage['scope'] is None or school.term_ref is None or school.cohort_ref is None:
        gaps.add('school_scope_unknown')
    if material.revision is None:
        gaps.add('document_version_unknown')
    if any(e.locator is None for e in items):
        gaps.add('document_locator_unknown')
    if any(e.scope is None for e in items):
        gaps.add('document_evidence_scope_unknown')
    if any(e.excerpt is None or not e.excerpt.strip() for e in items):
        gaps.add('document_content_unknown')
    parser = result.data.get('parser')
    if not isinstance(parser, str) or not parser.strip():
        parser = None
        gaps.add('document_parser_unknown')
    combined_coverage = dict(coverage)
    if gaps and combined_coverage['status'] == 'complete':
        combined_coverage['status'] = 'partial'
    data = dict(consumer_version=CONSUMER_VERSION, official=False,
        official_compliance=False, coverage=combined_coverage, parser=parser)
    observation = SchoolObservation(school, 'document', material.to_dict()['source_ref'],
        material.revision, data, (material,), items)
    return observation, tuple(sorted(gaps))


class DocumentConsumer:
    def __init__(self, mm_port, evidence_port, school_port):
        self.mm_port, self.evidence_port, self.school_port = mm_port, evidence_port, school_port

    def consume(self, *, invocation_ref, school_ref, material_ref, options, processing=None,
                binding=None, event=None, credential=None, observed_at=None):
        """One pass only. Publication uncertainty requires HOST reconciliation.

        The leaf holds no permission or result cache across calls/restarts. B07
        must not blindly re-ingest an unresolved key on a subsequent invocation.
        Unknown fields stay gaps; non-authoritative partial observations may be
        stored only if the final School-purpose gate independently permits it.
        """
        frozen_import = any(value is not None for value in (binding, event, credential, observed_at))
        if frozen_import and (any(value is None for value in (binding, event, credential, observed_at))
                or type(self.evidence_port) is not B10DocumentEvidencePort):
            return _no_content('unknown', ('document_import_binding_required',))
        try:
            _input(invocation_ref, school_ref, material_ref, options)
        except (ValueError, TypeError):
            return _no_content('unknown', ('document_input_unresolved',))
        result = None
        authority = None
        if processing is not None:
            try:
                _require(type(processing) is DocumentProcessingInvocation)
                authority = processing.begin(material_ref, options)
                authority.check('release')
            except Exception:
                return _no_content('unknown', ('document_processing_authority_unknown',))
        try:
            released = self.mm_port.read_document(invocation_ref=invocation_ref,
                material_ref=material_ref, options=dict(options))
            _require(type(released) is ReleasedDocument)
            _opaque(released.release_ref)
            _require(type(released.result) is CapabilityResult)
            result = released.result
            result.validate()
            if result.status not in ('ok', 'partial'):
                state = 'unknown' if result.status == 'empty' else result.status
                return _no_content(state, (*result.gaps, 'document_content_unresolved'), capability=result)
            items = _items(result, material_ref)
            if not items:
                return _no_content('unknown', (*result.gaps, 'document_evidence_missing'), capability=result)
            # OCR cannot be smuggled through the native/no-grant path. Image
            # provider processing belongs to inspect_visual, outside this leaf.
            if any(e.evidence_kind == 'ocr' for e in items) and authority is None:
                return _no_content('unknown', ('document_processing_authority_unknown',), capability=result)
            bound = self.evidence_port.bind_document(invocation_ref=invocation_ref, released=released)
            if authority is not None:
                _require(type(self.evidence_port) is B10DocumentEvidencePort)
                selection = self.evidence_port.selection
                principal = authority.binding['principal']
                _require(selection.owner == principal['owner'] and selection.task == principal['task'])
            observation, gaps = _observation(school_ref, material_ref, result, items, bound)
        except PermissionError:
            return _no_content('unknown' if frozen_import else 'needs_authorization',
                ('document_current_authority_required',), capability=result)
        except (ValueError, TypeError, KeyError):
            return _no_content('unknown', ('document_port_contract_invalid',), capability=result)
        except Exception:
            return _no_content('unknown' if frozen_import else 'unavailable',
                ('document_dependency_unavailable',), capability=result)
        if authority is not None:
            try:
                # B05 release itself performs the fresh pre-release check. A
                # second current check suppresses revocation during release.
                authority.release()
                authority.check('release')
            except Exception:
                return _no_content('unknown', (*gaps, 'document_processing_authority_unknown'), capability=result)
        try:
            original_observation = c.canonical_json(observation.to_dict())
            release_ref = authority if authority is not None else released.release_ref
            unchanged = None
            if frozen_import:
                port = self.school_port.for_publication(observation=observation,
                    gaps=gaps, release_ref=release_ref, evidence_ref=bound.evidence_ref)
                selection = self.evidence_port.selection
                _require(port.check_document_import(selection, binding=binding,
                    event=event, credential=credential) is True)
                response = port.submit_document(observation, binding=binding,
                    event=event, credential=credential, observed_at=observed_at)
                _require(type(response) is dict and set(response) == {'status', 'data', 'gaps'}
                    and response['status'] == 'ok' and response['gaps'] == [])
                data = response['data']
                _require(type(data) is dict and set(data) == {'receipts', 'unchanged'}
                    and type(data['unchanged']) is bool and type(data['receipts']) is list
                    and len(data['receipts']) == 1)
                _require(port.check_document_import(selection, binding=binding,
                    event=event, credential=credential) is True)
                publication = PublicationResult('released', data['receipts'][0])
                unchanged = data['unchanged']
            else:
                # Stage-A injected publication ports retain their existing
                # contract. Native ING-D006 assembly always supplies the four
                # explicit host import arguments above; there is no fallback
                # to this branch after a frozen-port failure.
                publication = self.school_port.publish_current(invocation_ref=invocation_ref,
                    observation=observation, gaps=gaps, release_ref=release_ref,
                    evidence_ref=bound.evidence_ref)
            _require(c.canonical_json(observation.to_dict()) == original_observation)
            _require(type(publication) is PublicationResult)
            _require(publication.status in ('released', 'needs_authorization', 'unavailable', 'unknown'))
            receipt = _receipt(publication.receipt, observation, gaps) if publication.receipt is not None else None
            if authority is not None:
                try:
                    authority.check('release')
                except Exception:
                    return _no_content('unknown', (*gaps, 'document_processing_authority_unknown',
                        'document_submission_unknown'), capability=result, receipt=receipt)
            if publication.status != 'released':
                state = 'unknown' if authority is not None else publication.status
                return _no_content(state, (*gaps, 'school_document_release_denied',
                    'document_submission_unknown') if receipt is None else (*gaps, 'school_document_release_denied'),
                    capability=result, receipt=receipt)
            if receipt is None:
                return _no_content('unknown', (*gaps, 'document_submission_unknown'), capability=result)
            if receipt['status'] not in ('accepted', 'duplicate'):
                return _no_content('unknown', (*gaps, 'document_publication_' + receipt['status']),
                    capability=result, receipt=receipt)
            return DocumentConsumeResult(SchoolRead('partial' if gaps else 'ok', (observation,), gaps),
                receipt, result.usage_refs, result.job_ref, unchanged)
        except PermissionError:
            return _no_content('unknown' if frozen_import or authority is not None else 'needs_authorization',
                (*gaps, 'school_document_consent_required',
                'document_submission_unknown'), capability=result)
        except Exception:
            # Includes EOF/timeout AFTER a possible commit. No retry and no
            # claim that a missing response proves the write did not happen.
            return _no_content('unknown', (*gaps, 'document_submission_unknown'), capability=result)
