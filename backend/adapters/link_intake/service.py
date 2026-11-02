"""Host-only foundation orchestration. No Store writes, tool registration or sends.

Ports are configured by the host. Model inputs are only URL/options, candidate
IDs, retained reference IDs and finite requested output names.
"""
from collections.abc import Mapping
from dataclasses import dataclass,replace
from datetime import datetime,timezone
from types import MappingProxyType
import uuid
import hashlib
from adapters.capability_contracts import MaterialRef, CapabilityResult
from assisthub_core.core_protocol import CoreError, CoreUnavailable
from .contracts import Candidate, LinkResolution, Receipt, ContractError, safe_url, instant, bounded_text
from .fetch import FetchError, VerifiedStage
from .errors import ProviderResolutionError, _validated_reason
from .retention import AuthorizationError, HostBinding

OUTPUTS=frozenset(('transcript','summary','translation','ocr','evidence','frames','document'))

@dataclass(frozen=True)
class DeliveryBinding:
    """Privileged host-selected delivery target; no model JSON constructor."""
    target: str
    request_key: str
    def __post_init__(self):
        bounded_text(self.target,'delivery_target'); bounded_text(self.request_key,'delivery_request_key')

class ProviderRegistry:
    """Foundation sole owner. Leaves register via injected mapping, no edits here."""
    def __init__(self,providers):
        if not isinstance(providers,Mapping): raise ValueError('provider_mapping_required')
        self.providers=MappingProxyType(dict(providers))
    def resolve(self,url,host_ctx):
        http_failures=[]; payload_failures=[]; unknown_failure=False
        for name,provider in self.providers.items():
            matched=False
            try:
                if provider.can_handle(url) is not True: continue
                matched=True
                result=provider.resolve(url,host_ctx)
                if not isinstance(result,LinkResolution): raise ContractError('resolution_required')
                result.validate()
                if result.source!=name: raise ContractError('provider_source_mismatch')
                return result
            except ProviderResolutionError as exc:
                reason=_validated_reason(exc)
                if matched and reason is not None: payload_failures.append(reason)
                else: unknown_failure=True
            except FetchError as exc:
                if type(exc) is FetchError and exc.args==('request_cancelled',):
                    # Cancellation ends resolution, including provider fallback.
                    raise
                # Only typed failure from a matching resolver counts. Never keep
                # exception text, causes, response objects or arbitrary metadata.
                try: code=getattr(exc,'http_status',None)
                except Exception: code=None
                if matched and type(code) is int and 100<=code<=599:
                    http_failures.append(code)
                else: unknown_failure=True
            except Exception:
                # Unknown/probe failures never supply a category or block success.
                unknown_failure=True
                continue
        if payload_failures:
            reasons=set(payload_failures)
            for code in http_failures:
                reasons.add('private' if code in (401,403) else 'deleted' if code in (404,410)
                            else 'rate_limited' if code==429 else 'unavailable')
            # A payload-specific claim requires agreement and no unknown conflict.
            # Never reinterpret unknown/platform text or invent HTTP evidence.
            if unknown_failure or len(reasons)!=1:
                raise ProviderResolutionError('unavailable')
            if not http_failures:
                raise ProviderResolutionError(next(iter(reasons)))
            # Consistent observed HTTP evidence retains the accepted HTTP mapping.
        if http_failures:
            # Deterministic evidence precedence, not a claim about the cause of
            # denial or a proof that every provider found the source absent.
            priority=lambda code: (0 if code==403 else 1 if code==401 else
                                   2 if code==429 else 4 if code in (404,410) else 3,code)
            raise FetchError('http_failed',http_status=min(http_failures,key=priority))
        raise LookupError('no_provider_resolution')
    def validate_original(self,resolution,candidate,stage):
        """Invoke only the explicit owner; no matching, fallback or network resolve.

        Only literal None succeeds. Metadata mutation conflicts with every typed
        claim. The host separately rechecks actual staged bytes even on failure.
        """
        reason='unavailable'
        try:
            if (type(resolution) is not LinkResolution or type(candidate) is not Candidate
                    or type(stage) is not VerifiedStage):
                raise ContractError('original_validation_binding_invalid')
            resolution.validate(); candidate.validate()
            if candidate not in resolution.candidates:
                raise ContractError('original_validation_candidate_invalid')
            provider=self.providers[resolution.source]
            resolution_before=resolution.to_dict(); candidate_before=candidate.to_dict()
            stage_before=replace(stage)
            try:
                # Class-declared implementation: dynamic __getattr__/instance
                # callback factories cannot supply an implicit success method.
                result=type(provider).validate_original(provider,resolution,candidate,stage)
                reason=None if result is None else 'unavailable'
            except ProviderResolutionError as exc:
                reason=_validated_reason(exc) or 'unavailable'
            except Exception:
                reason='unavailable'
            if (resolution.to_dict()!=resolution_before or candidate.to_dict()!=candidate_before
                    or stage!=stage_before):
                reason='unavailable'
            if reason is None: return None
        except Exception:
            reason='unavailable'
        # Fresh finite exception outside handlers: never carry raw leaf causes,
        # HTTP status, credentials, response objects or arbitrary exception text.
        raise ProviderResolutionError(reason)

class LinkIntakeService:
    def __init__(self,providers,fetcher,core,retention,binding,locators,*,clock=None,
                 provider_context=None,deriver=None,publisher=None,binary_validation_sources=(),input_validator=None):
        if not isinstance(binding,HostBinding): raise ValueError('host_binding_required')
        self.providers=providers; self.fetcher=fetcher; self.core=core
        self.retention=retention; self.binding=binding; self.locators=locators
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.provider_context=MappingProxyType(dict(provider_context or {}))
        if (type(binary_validation_sources) not in (tuple,frozenset,set)
                or binary_validation_sources and (not isinstance(providers,ProviderRegistry)
                    or not set(binary_validation_sources)<=set(providers.providers))):
            raise ValueError('binary_validation_sources_invalid')
        self.binary_validation_sources=frozenset(binary_validation_sources)
        if input_validator is not None and not callable(input_validator):raise ValueError('input_validator_invalid')
        self.input_validator=input_validator or safe_url
        self.deriver=deriver; self.publisher=publisher; self._staged={}; self._jobs={}; self._deliveries={}; self._delivery_intents={}; self._resolved=set()
    def resolve(self,url,options=None):
        try:
            if options is not None and (not isinstance(options,Mapping) or options):
                raise ContractError('unknown_resolve_options')
            try:self.input_validator(url)
            except ContractError as exc:
                if exc.args==('unsupported_query',):return Receipt('resolve','unavailable',reason='unsupported_query')
                raise
            self.retention.authorize(self.binding,{'url':url},'resolve')
            resolution=self.providers.resolve(url,self.provider_context)
            if self.clock()<instant(resolution.resolved_at) or self.clock()>=instant(resolution.expires_at):
                raise ContractError('resolution_expired')
            self.retention.authorize(self.binding,resolution.to_dict(),'resolve')
            self._resolved.add(resolution)
            return Receipt('resolve','ok',resolution)
        except AuthorizationError: return Receipt('resolve','needs_authorization',reason='current_authority_required')
        except ProviderResolutionError as exc:
            reason=_validated_reason(exc)
            if reason is None: return Receipt('resolve','failed',reason='resolution_failed')
            return Receipt('resolve','needs_authorization' if reason=='private' else 'unavailable',reason=reason)
        except FetchError as exc:
            if type(exc) is FetchError and exc.args==('request_cancelled',):
                return Receipt('resolve','unavailable',reason='request_cancelled')
            try: code=getattr(exc,'http_status',None)
            except Exception: code=None
            if type(code) is not int or not 100<=code<=599:
                return Receipt('resolve','failed',reason='resolution_failed')
            if code in (401,403):
                # Denial can have causes beyond missing credentials. No claim
                # that adding credentials suffices, and no host grant bypass.
                return Receipt('resolve','needs_authorization',reason='http_access_denied')
            reason='not_found' if code in (404,410) else 'rate_limited' if code==429 else 'http_unavailable'
            return Receipt('resolve','unavailable',reason=reason)
        except Exception: return Receipt('resolve','failed',reason='resolution_failed')
    def fetch(self,resolution,candidate_ids):
        try:
            if not isinstance(resolution,LinkResolution): raise ContractError('resolution_required')
            resolution.validate()
            if resolution not in self._resolved: raise ContractError('unissued_resolution')
            if self.clock()<instant(resolution.resolved_at) or self.clock()>=instant(resolution.expires_at):
                raise ContractError('resolution_expired')
            if (not isinstance(candidate_ids,(list,tuple)) or not candidate_ids
                    or not all(isinstance(x,str) for x in candidate_ids)
                    or len(set(candidate_ids))!=len(candidate_ids)):
                raise ContractError('candidate_ids_invalid')
            candidates={c.candidate_id:c for c in resolution.candidates}
            if not set(candidate_ids)<=set(candidates): raise ContractError('unknown_candidate')
        except Exception: return (Receipt('fetch','failed',reason='fetch_input_invalid'),)
        receipts=[]
        for candidate_id in candidate_ids:
            stage=None
            try:
                self.retention.authorize(self.binding,resolution.to_dict(),'fetch')
                candidate=candidates[candidate_id]
                url=self.locators.resolve(candidate.locator,binding=self.binding)
                stage=self.fetcher.fetch(candidate,url)
                self.fetcher.verify_representation(stage,candidate.mime)
                if (candidate.mime in ('text/html','application/json','text/plain')
                        or resolution.source in self.binary_validation_sources):
                    parser_stage=stage; stage=replace(parser_stage)
                    try:
                        if self.providers.validate_original(resolution,candidate,parser_stage) is not None:
                            raise ProviderResolutionError('unavailable')
                    finally:
                        self.fetcher.verify(stage)
                        if parser_stage!=stage: raise FetchError('staged_file_changed')
                self.retention.authorize(self.binding,resolution.to_dict(),'fetch')
                token='stage:'+uuid.uuid4().hex
                self._staged[token]={'stage':stage,'resolution':resolution,'candidate':candidate,
                                     'state':'fetched','material':None,'receipt':None}
                receipts.append(Receipt('fetch','ok',token))
            except AuthorizationError:
                cleaned=stage is None or self._discard_stage(stage)
                receipts.append(Receipt('fetch','needs_authorization',reason='current_authority_required' if cleaned else 'staging_cleanup_failed'))
            except ProviderResolutionError as exc:
                cleaned=stage is None or self._discard_stage(stage)
                reason=_validated_reason(exc)
                if cleaned and reason is not None:
                    receipts.append(Receipt('fetch','needs_authorization' if reason=='private' else 'unavailable',reason=reason))
                else:
                    receipts.append(Receipt('fetch','failed',reason='semantic_validation_failed' if cleaned else 'staging_cleanup_failed'))
            except FetchError as exc:
                cleaned=stage is None or self._discard_stage(stage)
                if type(exc) is FetchError and exc.args==('request_cancelled',):
                    # Cancellation is terminal for this request, not a failed
                    # acquisition to retry or a reason to fetch another candidate.
                    receipts.append(Receipt('fetch','unavailable' if cleaned else 'failed',
                        reason='request_cancelled' if cleaned else 'staging_cleanup_failed'))
                    break
                try:code=getattr(exc,'http_status',None)
                except Exception:code=None
                if cleaned and type(code) is int and 100<=code<=599:
                    reason=('http_access_denied' if code in (401,403) else 'not_found' if code in (404,410)
                            else 'rate_limited' if code==429 else 'http_unavailable')
                    receipts.append(Receipt('fetch','needs_authorization' if code in (401,403) else 'unavailable',reason=reason))
                    continue
                reason='fetch_failed'
                if (type(exc) is FetchError and len(exc.args)==1 and type(exc.args[0]) is str
                        and exc.args[0] in ('representation_mismatch','response_media_type_invalid',
                                            'unsafe_address','size_limit','request_deadline')):
                    reason=exc.args[0]
                receipts.append(Receipt('fetch','failed',reason=reason if cleaned else 'staging_cleanup_failed'))
            except Exception:
                cleaned=stage is None or self._discard_stage(stage)
                receipts.append(Receipt('fetch','failed',reason='fetch_failed' if cleaned else 'staging_cleanup_failed'))
        return tuple(receipts)
    def _discard_stage(self,stage):
        """Only verified host-owned unadopted staging; never leak cleanup errors."""
        try:
            self.fetcher.discard(stage)
            return True
        except Exception:
            return False
    def discard_unadopted(self,staged_ref):
        """Host teardown for a known no-effect acquisition; unknown adoption stays.

        Only fetched/explicitly rejected Core requests may be disposed before
        expiry. Never delete adopted originals or uncertain/in-flight stages.
        """
        entry=self._staged.get(staged_ref)
        if entry is None or entry['state']!='fetched' or entry['material'] is not None:
            return False
        if not self._discard_stage(entry['stage']):return False
        del self._staged[staged_ref]
        return True
    def adopt(self,staged_ref):
        if not isinstance(staged_ref,str) or staged_ref not in self._staged:
            return Receipt('adopt','failed',reason='unknown_staged_ref')
        entry=self._staged[staged_ref]; material=entry['material']
        if entry['receipt'] is not None:
            try: self._current(entry['receipt'].result,'adopt',entry['receipt'].original)
            except AuthorizationError: return Receipt('adopt','needs_authorization',reason='current_authority_required')
            return entry['receipt']
        if entry['state']=='unknown': return Receipt('adopt','unknown',reason='adoption_unknown_no_resend')
        if entry['state']=='rejected': return Receipt('adopt','failed',reason='staging_cleanup_failed')
        try:
            resolution=entry['resolution']; candidate=entry['candidate']; stage=entry['stage']
            self.retention.authorize(self.binding,material or resolution.to_dict(),'adopt')
            if material is None:
                if self.clock()>=instant(resolution.expires_at) or self.clock()>=instant(candidate.expires_at):
                    raise FetchError('staging_expired')
                try:
                    self.fetcher.verify_representation(stage,candidate.mime)
                    if resolution not in self._resolved or candidate not in resolution.candidates:
                        raise ProviderResolutionError('unavailable')
                    if (candidate.mime in ('text/html','application/json','text/plain')
                            or resolution.source in self.binary_validation_sources):
                        parser_stage=stage; stage=replace(parser_stage)
                        try:
                            if self.providers.validate_original(resolution,candidate,parser_stage) is not None:
                                raise ProviderResolutionError('unavailable')
                        finally:
                            self.fetcher.verify(stage)
                            if parser_stage!=stage: raise FetchError('staged_file_changed')
                except ProviderResolutionError as exc:
                    entry['state']='rejected'
                    cleaned=self._discard_stage(stage)
                    if cleaned: del self._staged[staged_ref]
                    reason=_validated_reason(exc)
                    if cleaned and reason is not None:
                        return Receipt('adopt','needs_authorization' if reason=='private' else 'unavailable',reason=reason)
                    return Receipt('adopt','failed',reason='semantic_validation_failed' if cleaned else 'staging_cleanup_failed')
                except Exception:
                    # No Core effect has started. A changed/unverifiable path is
                    # preserved and quarantined; it must never be adopted/retried.
                    entry['state']='rejected'
                    cleaned=self._discard_stage(stage)
                    if cleaned: del self._staged[staged_ref]
                    return Receipt('adopt','failed',reason='representation_verification_failed' if cleaned else 'staging_cleanup_failed')
                self.retention.authorize(self.binding,resolution.to_dict(),'adopt')
                source={'source':resolution.source,'source_id':resolution.source_id,
                        'url':resolution.canonical_url,'access':resolution.access}
                # Only the existing finite host service; never inline bytes/base64.
                entry['state']='unknown'
                args={
                    'staged_name':stage.name,'declared_mime':candidate.mime,
                    'original_name':candidate.original_name,'source_ref':source}
                # A separate narrow host may receive the already-verified FD.
                # Existing same-UID Core hosts retain their original port.
                adopter=getattr(self.core,'adopt_staged',None)
                result=adopter(stage,args) if callable(adopter) else self.core.service('materials','adopt_original',args)
                if (not isinstance(result,dict) or set(result)!={'sha256','media_type','bytes','blob_ref'}
                        or result['sha256']!=stage.sha256 or result['media_type']!=candidate.mime
                        or type(result['bytes']) is not int or result['bytes']!=stage.bytes
                        or result['blob_ref']!=stage.sha256):
                    return Receipt('adopt','unknown',reason='adoption_receipt_mismatch')
                material=MaterialRef(source,None,result['sha256'],result['media_type'],candidate.original_name,
                                     result['blob_ref'],stage.fetched_at,(),'original')
                entry['material']=material; entry['state']='adopted'
            opaque=self.retention.retain(material,self.binding)
            entry['receipt']=Receipt('adopt','ok',opaque,material)
            return entry['receipt']
        except AuthorizationError:
            return Receipt('adopt','needs_authorization',original=material,reason='current_authority_required')
        except CoreUnavailable:
            entry['state']='unknown'
            return Receipt('adopt','unknown',reason='adoption_unknown_no_resend')
        except CoreError:
            entry['state']='fetched'
            return Receipt('adopt','failed',reason='core_adoption_rejected')
        except FetchError: return Receipt('adopt','failed',reason='staging_verification_failed')
        except Exception:
            return Receipt('adopt','partial' if material is not None else 'unknown',original=material,
                           reason='retention_failed' if material is not None else 'adoption_failed')
    def read(self,opaque_ref,reader):
        material=self.retention.get(opaque_ref,self.binding,'read')
        content=reader(material)
        current=self.retention.get(opaque_ref,self.binding,'read')
        if current!=material or not isinstance(content,bytes) or hashlib.sha256(content).hexdigest()!=material.sha256.lower():
            raise ValueError('original_bytes_mismatch')
        return content
    def derive(self,opaque_ref,requested_outputs):
        material=None; pending=None
        try:
            material=self.retention.get(opaque_ref,self.binding,'derive')
            if (not isinstance(requested_outputs,(list,tuple)) or not requested_outputs
                    or not all(isinstance(x,str) and x in OUTPUTS for x in requested_outputs)
                    or len(set(requested_outputs))!=len(requested_outputs)):
                raise ValueError('outputs_invalid')
            outputs=tuple(sorted(requested_outputs)); key=(opaque_ref,outputs)
            if key in self._jobs:
                self._current(opaque_ref,'derive',self._jobs[key].original)
                return self._jobs[key]
            if self.deriver is None: return Receipt('derive','unavailable',original=material,reason='derive_unconfigured')
            # Port MUST own durable MM job state, current auth and no-resend on restart.
            pending=Receipt('derive','unknown',original=material,reason='derive_state_unknown_no_resend')
            self._jobs[key]=pending
            result=self.deriver.derive(material,outputs,opaque_ref=opaque_ref,binding=self.binding,
                                       authorize=lambda:self._current(opaque_ref,'derive',material)==material)
            self._current(opaque_ref,'derive',material)
            if not isinstance(result,CapabilityResult): raise ValueError('derive_receipt_required')
            result.validate()
            receipt=Receipt('derive',result.status,result.to_dict(),material)
            self._jobs[key]=receipt
            return receipt
        except AuthorizationError: return Receipt('derive','needs_authorization',original=material,reason='current_authority_required')
        except Exception:
            if pending is not None: return pending
            return Receipt('derive','failed',original=material,reason='derive_failed')
    def publish(self,selection,delivery_binding):
        originals=[]; pending=None
        try:
            if (not isinstance(delivery_binding,DeliveryBinding) or not isinstance(selection,(list,tuple))
                    or not selection or not all(isinstance(ref,str) for ref in selection)
                    or len(set(selection))!=len(selection)):
                raise ValueError('publish_input_invalid')
            selection=tuple(selection)
            for opaque in selection: originals.append(self.retention.get(opaque,self.binding,'export'))
            key=delivery_binding.request_key
            intent=(delivery_binding.target,tuple(sorted(zip(selection,originals),key=lambda pair:pair[0])))
            if key in self._deliveries:
                if self._delivery_intents[key]!=intent:
                    return Receipt('publish','failed',reason='delivery_intent_conflict')
                return self._deliveries[key]
            if self.publisher is None:
                return Receipt('publish','unavailable',{'originals':[m.to_dict() for m in originals]},reason='publish_unconfigured')
            # Publisher checks current authority immediately at actual egress and
            # owns delivery idempotency/no-resend; an export manifest is not delivery.
            pending=Receipt('publish','unknown',{'originals':[m.to_dict() for m in originals]},reason='delivery_unknown_no_resend')
            self._delivery_intents[key]=intent
            self._deliveries[key]=pending
            result=self.publisher.publish(tuple(originals),delivery_binding,binding=self.binding,
                                          authorize=lambda:self._authorize_selection(selection,originals))
            self._authorize_selection(selection,originals)
            if not isinstance(result,CapabilityResult): raise ValueError('delivery_receipt_required')
            result.validate()
            receipt=Receipt('publish',result.status,{'originals':[m.to_dict() for m in originals],
                                                   'delivery':result.to_dict()})
            self._deliveries[key]=receipt
            return receipt
        except AuthorizationError:
            return Receipt('publish','needs_authorization',reason='current_authority_required')
        except Exception:
            if pending is not None: return pending
            return Receipt('publish','failed',{'originals':[m.to_dict() for m in originals]},reason='publish_failed')
    def _current(self,opaque,action,expected):
        current=self.retention.get(opaque,self.binding,action)
        if current!=expected: raise AuthorizationError('exact_material_reference_changed')
        return current
    def _authorize_selection(self,selection,originals):
        for opaque,material in zip(selection,originals): self._current(opaque,'export',material)
        return True
    def gc(self):
        """Only expired verified unadopted staging. Never touch blobs/domain jobs.

        Unknown adoption retains bytes. Core itself removes staging on successful
        adoption; original and durable refs survive the ephemeral snapshot TTL.
        """
        count=0
        self._resolved={r for r in self._resolved if self.clock()<instant(r.expires_at)}
        for token,entry in list(self._staged.items()):
            if entry['state']=='fetched' and self.clock()>=min(instant(entry['resolution'].expires_at),instant(entry['candidate'].expires_at)):
                try: self.fetcher.discard(entry['stage'])
                except FetchError: continue
                del self._staged[token]; count+=1
        return count
