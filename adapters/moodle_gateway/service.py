"""Moodle orchestration through host-injected ports; no local Core writer.

Port contracts (I0 supplies the production implementations):
  read_cached(tool, params, *, owner_ref, account_ref, site_ref) -> {result, as_of}|None
  resolve_bundle(bundle_ref, owner_ref) -> {owner_ref, account_ref, site_ref, bundle}|None
  adopt_original(staging_ref, *, media_type, sha256, size) -> Core blob reference
  ingest(envelope) -> validated Core receipt
  enqueue_job(kind, payload, dedupe_key) -> {job_ref}
G3 supplies data.originals [{staging_ref, sha256, size}] for staged originals
and web snapshots alongside G0 evidence;
opaque staging references stay private and are never model arguments/results.
"""
import copy
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from uuid import uuid4
from adapters.capability_contracts import HOST_BINDING_FIELDS
from adapters.capability_contracts.mapping import to_core_semantics
from adapters.spool.spool import FileSpool
from assisthub_core import contracts as core_contracts
from assisthub_core.core_protocol import CoreUnavailable
from assisthub_core.tools.moodle_gateway import gateway_envelopes, blob_refs_for
from . import contract

logger = logging.getLogger(__name__)

_FORBIDDEN = frozenset(('cookie', 'cookies', 'authorization', 'sesskey', 'wstoken', 'token',
    'host', 'base_url', 'url', 'site_ref', 'account_ref', 'owner', 'owner_ref', 'chat',
    'chat_id', 'chat_ref', 'path', 'dir', 'staging_dir', 'file_path', 'blob_ref', 'blob_sha',
    'destination')) | HOST_BINDING_FIELDS
_SCOPE = frozenset(('course', 'term', 'campus', 'kind'))
_FRESHNESS = frozenset(('cached', 'current', 'force'))
_REF_FIELDS = frozenset(('site_ref', 'account_ref', 'course_id', 'kind', 'object_id'))
_SECRET = re.compile(r'^(sesskey|wstoken|token|access_token|refresh_token|authorization|cookie|cookies|password|api_key|key|signature|sig|x-amz-.+|x-goog-.+)$', re.I)
_PRIVATE_OUTPUT = (_FORBIDDEN - {'site_ref', 'account_ref', 'blob_ref', 'url'}) | {'staging_ref', 'originals', 'proposed_checkpoint'}


class InvalidArguments(ValueError):
    pass


def _timestamp(value):
    d = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if d.tzinfo is None:
        raise ValueError('Timestamp requires timezone')
    return d.astimezone(timezone.utc)


def _public(value, private_roots=()):
    """Remove transport/private sidecars recursively, including failure details."""
    if isinstance(value, dict):
        if 'source_ref' in value and isinstance(value.get('blob_ref'), str) and value['blob_ref'].startswith(('/', '~', 'staging:')):
            return None  # Pending originals have no model-visible private locator.
        allowed_path = value.get('kind') == 'dom_path'
        return {k: _public(v, private_roots) for k, v in value.items()
                if (k not in _PRIVATE_OUTPUT or k == 'path' and allowed_path) and not _SECRET.fullmatch(k)}
    if isinstance(value, list):
        return [safe for v in value if (safe := _public(v, private_roots)) is not None]
    if isinstance(value, str):
        if any(root and root in value for root in private_roots):
            return None
        if value.startswith(('/', '~', 'staging:')):
            return None
        if value.startswith(('http://', 'https://')):
            u = urlsplit(value)
            # Credential-free URLs; do not emit fragments or userinfo.
            host = u.netloc.rsplit('@', 1)[-1]
            return urlunsplit((u.scheme, host, u.path,
                urlencode([(k, v) for k, v in parse_qsl(u.query) if not _SECRET.fullmatch(k)]), ''))
    return value


def _evidences(value):
    if isinstance(value, dict):
        if {'source_ref', 'sha256', 'mime', 'blob_ref', 'kind'} <= value.keys():
            yield value
        else:
            for child in value.values():
                yield from _evidences(child)
    elif isinstance(value, list):
        for child in value:
            yield from _evidences(child)


class MoodleGatewayService:
    def __init__(self, node, core_port, *, host_ctx, publisher, packager, clock,
                 respond=core_contracts.make_tool_response):
        self.node, self.core = node, core_port
        self.host = copy.deepcopy(host_ctx)
        self.publisher, self.packager, self.clock = publisher, packager, clock
        self.respond = respond
        required = ('owner_ref', 'account_ref', 'site_ref', 'chat_ref', 'staging_dir', 'limits')
        if any(not self.host.get(k) for k in required):
            raise ValueError('Host bindings/configuration required')

    def _safe(self, value):
        return _public(value, (self.host['staging_dir'], self.host.get('spool_dir')))

    def _now(self):
        now = self.clock()
        return _timestamp(now) if isinstance(now, str) else now.astimezone(timezone.utc)

    def _error(self, tool, code):
        return self.respond(tool, 'unavailable', self._now().isoformat(), data=None,
                            capability_outcome='unavailable',
                            error={'code': code, 'message': 'Moodle operation unavailable: '+code})

    def _scan(self, value, trail=()):
        if isinstance(value, dict):
            for k, child in value.items():
                if not isinstance(k, str):
                    raise InvalidArguments()
                # Only the root ObjectRef's two identity fields may be compared
                # to host bindings; never accept these fields in other positions.
                identity = trail == ('object_ref',) and k in ('site_ref', 'account_ref')
                if k.lower() in _FORBIDDEN and not identity:
                    raise InvalidArguments()
                self._scan(child, (*trail, k))
        elif isinstance(value, (list, tuple)):
            for child in value:
                self._scan(child, trail)
        elif isinstance(value, str) and value.startswith(('/', '~')):
            raise InvalidArguments()

    def _arguments(self, params, extra, *, freshness=True):
        if extra:
            raise InvalidArguments()
        self._scan(params)
        if freshness and params.get('freshness') not in _FRESHNESS:
            raise InvalidArguments()
        if 'scope' in params and params['scope'] is not None:
            scope = params['scope']
            if not isinstance(scope, dict) or not set(scope) <= _SCOPE or any(
                    not isinstance(v, str) or not v.strip() for v in scope.values()):
                raise InvalidArguments()

    def _ref(self, ref):
        if not isinstance(ref, dict) or not set(ref) <= _REF_FIELDS:
            raise InvalidArguments()
        ref = copy.deepcopy(ref)
        for key in ('site_ref', 'account_ref'):
            if key in ref and ref[key] != self.host[key]:
                raise InvalidArguments()
            ref[key] = self.host[key]
        return contract.validate_object_ref(ref)

    def _identity_check(self, value):
        if isinstance(value, dict):
            if _REF_FIELDS <= set(value):
                if value['account_ref'] != self.host['account_ref']:
                    raise ValueError('Gateway returned cross-account data')
                # Gateway URL serialization may add a trailing slash to site_ref; same site only.
                if value['site_ref'] != self.host['site_ref']:
                    if str(value['site_ref']).rstrip('/') != self.host['site_ref'].rstrip('/'):
                        raise ValueError('Gateway returned cross-account data')
                    value['site_ref'] = self.host['site_ref']
            for child in value.values():
                self._identity_check(child)
        elif isinstance(value, list):
            for child in value:
                self._identity_check(child)

    def _call(self, operation, params):
        rid = str(uuid4())
        try:
            result = contract.validate_result(self.node.call(operation, params, request_id=rid))
        except contract.ContractError as exc:
            raise ValueError('Gateway result violates protocol') from exc
        if result['request_id'] != rid:
            raise ValueError('Gateway result mismatch')
        self._identity_check(result)
        return result

    def _response(self, tool, result, *, as_of=None, age=None, gaps=(), pending=0, explicit_ref=None):
        mapped = to_core_semantics(contract.to_capability_result(result))
        status = mapped.pop('status')
        # F0 retains the gateway envelope. Model-facing data is its material
        # payload; status/evidence/gaps still originate from the shared mapping.
        mapped['data'] = self._safe(result['data']) if status != 'unavailable' else None
        mapped['evidence'] = self._safe(result['evidence'])
        mapped['coverage_gaps'] = [g['name']+':'+g['status'] for g in result['coverage_gaps']] + list(gaps)
        mapped['pending_count'] = max(mapped['pending_count'], pending)
        reconcile = getattr(self.publisher, 'reconcile', None)
        updates = reconcile() if callable(reconcile) else []
        if updates:
            mapped['data'] = dict(mapped['data'] or {}, delivery_updates=self._safe(updates))
            mapped['coverage_gaps'].extend('delivery_'+u['detail'] for u in updates if u['status'] in ('unknown','failed'))
        if status == 'unavailable':
            # Keep needs_authorization from F0. Do not return a nested raw error
            # or capability payload which might contain transport credentials.
            code = mapped['error']['code']
            if code != 'needs_authorization':
                candidate = result['error']['code']
                code = candidate if re.fullmatch(r'[a-z][a-z0-9_]{0,80}', candidate) else 'gateway_unavailable'
            reason=result['error']['code']
            if not re.fullmatch(r'[a-z][a-z0-9_]{0,80}',reason):reason=code
            mapped['error'] = {'code': code, 'message': 'Moodle operation unavailable: '+reason}
        else:
            mapped['error'] = None
            if status == 'empty' and explicit_ref is not None:
                status = 'unknown'
                mapped['capability_outcome'] = 'unknown'
                mapped['coverage_gaps'].append('not_found:'+str(explicit_ref['kind'])+':'+str(explicit_ref['object_id']))
                mapped['data'] = None
            data = result.get('data')
            b = data.get('bundle') if isinstance(data, dict) else None
            if b is None and isinstance(data, dict) and isinstance(data.get('content'), dict) and 'assignment_ref' in data['content']:
                b = data['content']
            if b is None and isinstance(data, dict) and 'assignment_ref' in data:
                b = data
            if b is not None:
                complete = b['coverage']['complete_within_scope']
                mapped['data']['complete'] = complete
                if not complete:
                    status = 'unknown'
                    if mapped['capability_outcome'] != 'running':
                        mapped['capability_outcome'] = 'partial'
                    if not mapped['coverage_gaps']:
                        mapped['coverage_gaps'].append('bundle_incomplete')
            if mapped['coverage_gaps'] or mapped['pending_count']:
                status = 'unknown'
        return self.respond(tool, status, as_of or self._now().isoformat(), freshness_s=age, **mapped)

    def _catalog_ref(self, params, operation):
        identity = dict(params)
        identity.pop('freshness', None)
        scope_key = hashlib.sha256(core_contracts.canonical_json(identity).encode()).hexdigest()
        return {'site_ref': self.host['site_ref'], 'account_ref': self.host['account_ref'],
                'course_id': 'catalog', 'kind': operation, 'object_id': scope_key}

    def _adopt(self, result):
        sidecars = result['data'].get('originals', []) if isinstance(result['data'], dict) else []
        by_sha = {}
        for meta in sidecars:
            if not isinstance(meta, dict) or set(meta) != {'sha256', 'size', 'staging_ref'}:
                raise ValueError('Original metadata required')
            if meta['sha256'] in by_sha:
                raise ValueError('Duplicate original metadata')
            by_sha[meta['sha256']] = meta
        adopted, total = {}, 0
        private_evidence = []
        for ev in _evidences(result):
            if ev['kind'] != 'original' and not (ev['kind'] == 'web_snapshot' and ev['blob_ref'].startswith('staging:')):
                continue
            sha = ev['sha256']
            if sha not in adopted:
                meta = by_sha.get(sha)
                if not meta or meta['staging_ref'] != ev['blob_ref']:
                    raise ValueError('Original staging metadata missing')
                size = meta['size']
                if type(size) is not int or size < 0:
                    raise ValueError('Original byte count required')
                total += size
                limits = self.host['limits']
                if size > limits.get('max_file_bytes', 100*1024*1024) or total > limits.get('max_bundle_bytes', 512*1024*1024):
                    raise ValueError('Original size budget exceeded')
                ref = self.core.adopt_original(meta['staging_ref'], media_type=ev['mime'], sha256=sha, size=size)
                if ref != {'sha256': sha, 'media_type': ev['mime'], 'bytes': size}:
                    raise ValueError('Adopt receipt hash/size mismatch')
                adopted[sha] = ref
            if adopted[sha]['media_type'] != ev['mime']:
                raise ValueError('Conflicting evidence MIME')
            ev['blob_ref'] = 'blob:'+sha
            private_evidence.append(dict(ev, size=adopted[sha]['bytes']))
        return blob_refs_for(private_evidence)

    def _spool(self, stored, envelopes):
        root = self.host.get('spool_dir')
        if not root:
            raise ValueError('Host spool directory unavailable')
        limits = self.host['limits']
        spool = FileSpool(root, source='moodle', max_files=limits.get('spool_max_files', 1000),
                          max_bytes=limits.get('spool_max_bytes', 512*1024*1024))
        for env in envelopes:
            spool.append(env)
        return stored, ('not_persisted:spooled',), 1

    def _persist(self, result, params, operation):
        stored = copy.deepcopy(result)
        data = stored.get('data')
        if stored['outcome'] not in ('ok', 'partial') or data is None:
            return result, (), 0
        if operation == 'bundle' and isinstance(data, dict) and data.get('bundle') and hasattr(self.core, 'bundle_reference'):
            data['bundle_ref'] = self.core.bundle_reference(data['bundle'])
        if operation in ('catalog', 'changes') and isinstance(data, dict):
            data['catalog_ref'] = self._catalog_ref(params, operation)
        observed_at = self._now().isoformat()
        attempt = '%020d-%s' % (time.time_ns(), uuid4())
        try:
            refs = self._adopt(stored)
        except (CoreUnavailable, ConnectionError, OSError, TimeoutError):
            # Retain private staging sidecars durably. I0's replay submit must
            # finish adoption before marking original material persisted. Plain
            # Store.ingest can only preserve this explicitly incomplete metadata.
            stored = copy.deepcopy(result)
            if operation in ('catalog', 'changes') and isinstance(stored['data'], dict):
                stored['data']['catalog_ref'] = self._catalog_ref(params, operation)
            stored['outcome'] = 'partial'
            stored['coverage_gaps'].append({'name': 'original_adoption_pending', 'status': 'not_checked'})
            b = stored['data'].get('bundle') if isinstance(stored['data'], dict) else None
            if b is None and isinstance(stored['data'], dict) and isinstance(stored['data'].get('content'), dict) and 'assignment_ref' in stored['data']['content']:
                b = stored['data']['content']
            if b is None and isinstance(stored['data'], dict) and 'assignment_ref' in stored['data']:
                b = stored['data']
            if b is not None:
                b['coverage']['complete_within_scope'] = False
            envelopes = gateway_envelopes(stored, observed_at=observed_at, attempt_id=attempt)
            return self._spool(stored, envelopes)
        # A resource read must provide content, not just a filename. Parse only
        # adopted, host-identity-checked originals; persist the derived text so
        # cached reads carry the same evidence and honest extraction gaps.
        if operation=='read' and data.get('module_type')=='resource':
            from .pdf_text import extract_pdf, extract_docx
            data['extracted_files']=[]
            texts=[];seen=set()
            def extraction_gap(name,status):
                gap=dict(name=name,status=status)
                stored['coverage_gaps'].append(gap)
                data['coverage']['items'].append(dict(gap))
            for ev in stored['evidence']:
                if ev['kind']!='original' or ev['sha256'] in seen:continue
                seen.add(ev['sha256'])
                if ev['mime'] in ('application/pdf','application/vnd.openxmlformats-officedocument.wordprocessingml.document'):
                    extracted=(extract_pdf if ev['mime']=='application/pdf' else extract_docx)(self.core,ev)
                    data['extracted_files'].append(extracted)
                    texts.extend('PDF page '+str(p['page'])+'\n'+p['text'] for p in extracted['pages'])
                    texts.extend('DOCX paragraph '+str(p['paragraph'])+'\n'+p['text'] for p in extracted.get('paragraphs',[]))
                    if extracted['status']!='fetched':
                        extraction_gap(extracted['reason']+':'+ev['sha256'],extracted['status'])
                else:
                    extraction_gap('resource_text_unsupported:'+ev['sha256'],'not_checked')
            data['text']='\n\n'.join(texts)
            if stored['coverage_gaps']:
                stored['outcome']='partial';data['coverage']['complete_within_scope']=False
        envelopes = gateway_envelopes(stored, observed_at=observed_at, attempt_id=attempt)
        for env in envelopes:
            env['blob_refs'] = refs
        try:
            for envelope in envelopes:
                receipt = self.core.ingest(envelope)
                core_contracts.validate_receipt(receipt)
                if receipt['idempotency_key'] != envelope['idempotency_key'] or receipt['content_hash'] != envelope['content_hash']:
                    raise ValueError('Mismatched ingest receipt')
                if receipt['status'] not in core_contracts.SPOOL_RELEASABLE:
                    raise ValueError('Ingest rejected')
        except (CoreUnavailable, ConnectionError, OSError, TimeoutError):
            return self._spool(stored, envelopes)
        return stored, (), 0

    def _read(self, tool, operation, params, explicit_ref=None):
        if params['freshness'] == 'cached':
            cached = self.core.read_cached(tool, params, owner_ref=self.host['owner_ref'],
                account_ref=self.host['account_ref'], site_ref=self.host['site_ref'])
            if cached is None:
                return self.respond(tool, 'unknown', self._now().isoformat(),
                                    capability_outcome='unknown', coverage_gaps=['cache_miss'])
            r = contract.validate_result(cached['result'])
            self._identity_check(r)
            age = (self._now()-_timestamp(cached['as_of'])).total_seconds()
            gaps = []
            if age < 0:
                gaps.append('cached_time_in_future')
            if age > self.host['limits'].get('max_cache_age_s', 900):
                gaps.append('cached_as_of:'+cached['as_of'])
            return self._response(tool, r, as_of=cached['as_of'], age=age, gaps=gaps, explicit_ref=explicit_ref)
        r = self._call(operation, params)
        r, gaps, pending = self._persist(r, params, operation)
        return self._response(tool, r, gaps=gaps, pending=pending, explicit_ref=explicit_ref)

    def search_moodle(self, query: str | None = None, scope: dict | None = None,
                      freshness: str = 'cached', **extra) -> dict:
        tool = 'search_moodle'
        try:
            p = dict(query=query, scope=scope, freshness=freshness)
            self._arguments(p, extra)
            if not isinstance(query, str) or not query.strip():
                raise InvalidArguments()
            return self._read(tool, 'catalog', p)
        except (InvalidArguments, contract.ContractError):
            return self._error(tool, 'invalid_arguments')
        except Exception as exc:
            logger.warning('%s failed: %s', tool, type(exc).__name__)
            return self._error(tool, 'gateway_unavailable')

    def read_moodle(self, object_ref: dict | None = None, freshness: str = 'cached', **extra) -> dict:
        tool = 'read_moodle'
        try:
            p = dict(object_ref=object_ref, freshness=freshness)
            self._arguments(p, extra)
            p['object_ref'] = self._ref(object_ref)
            return self._read(tool, 'read', p, p['object_ref'])
        except (InvalidArguments, contract.ContractError):
            return self._error(tool, 'invalid_arguments')
        except Exception as exc:
            logger.warning('%s failed: %s', tool, type(exc).__name__)
            return self._error(tool, 'gateway_unavailable')

    def _queue_bundle(self, tool, p):
        payload = dict(p, owner_ref=self.host['owner_ref'], account_ref=self.host['account_ref'],
                       site_ref=self.host['site_ref'], chat_ref=self.host['chat_ref'])
        # Job routing comes exclusively from the host. No model destinations.
        key = 'moodle_bundle:'+hashlib.sha256(core_contracts.canonical_json(payload).encode()).hexdigest()
        job = self.core.enqueue_job('moodle_bundle', payload, key)
        if not isinstance(job.get('job_ref'), str) or not job['job_ref']:
            raise ValueError('Job receipt required')
        return self.respond(tool, 'unknown', self._now().isoformat(), data=self._safe({'job_ref': job['job_ref']}),
                            capability_outcome='running', pending_count=1, coverage_gaps=['bundle_processing'])

    def get_moodle_assignment_bundle(self, object_ref: dict | None = None, query: str | None = None,
                                    include_personal: bool = False, freshness: str = 'cached', **extra) -> dict:
        tool = 'get_moodle_assignment_bundle'
        try:
            p = dict(object_ref=object_ref, query=query, include_personal=include_personal, freshness=freshness)
            self._arguments(p, extra)
            if (object_ref is None) == (query is None) or type(include_personal) is not bool:
                raise InvalidArguments()
            if query is not None and (not isinstance(query, str) or not query.strip()):
                raise InvalidArguments()
            if object_ref is not None:
                p['object_ref'] = self._ref(object_ref)
                # G3 verifies course modules against the scoped catalog before
                # reading; cmid must never be relabelled as an instance ID.
                if p['object_ref']['kind'] not in ('assignment', 'course_module'):
                    raise InvalidArguments()
            if freshness == 'cached':
                return self._read(tool, 'bundle', p, p['object_ref'])
            if self.host['limits'].get('bundle_estimate_s', 0) > self.host['limits'].get('bundle_sync_timeout_s', 120):
                return self._queue_bundle(tool, p)
            if query is not None:
                resolved = self._call('catalog', {'query': query, 'resolve': True, 'freshness': freshness})
                if resolved['outcome'] not in ('ok', 'partial'):
                    return self._response(tool, resolved, gaps=['reference_unresolved'] if resolved['outcome'] == 'empty' else ())
                data = resolved['data'] or {}
                candidates = data.get('candidates', data.get('catalog', []))
                if len(candidates) != 1 or resolved['outcome'] == 'partial':
                    # Preserve the existing candidate listing without silently
                    # choosing an assign over a matching external component.
                    for candidate in candidates:
                        if candidate.get('module_type') == 'lti':
                            candidate['status'] = 'external_handoff'
                    resolved, gaps, pending = self._persist(resolved, p, 'catalog')
                    return self._response(tool, resolved, gaps=(*gaps,
                        'reference_ambiguous' if len(candidates) > 1 else 'reference_unresolved'), pending=pending)
                candidate = candidates[0]
                p['object_ref'] = self._ref(candidate.get('object_ref', candidate))
                if p['object_ref']['kind'] not in ('assignment', 'course_module'):
                    raise InvalidArguments()
                if p['object_ref']['kind'] == 'course_module' and candidate.get('module_type') != 'assign':
                    raise InvalidArguments()
            return self._read(tool, 'bundle', p, p['object_ref'])
        except (InvalidArguments, contract.ContractError):
            return self._error(tool, 'invalid_arguments')
        except Exception as exc:
            logger.warning('%s failed: %s', tool, type(exc).__name__)
            return self._error(tool, 'gateway_unavailable')

    def get_moodle_changes(self, scope: dict | None = None, freshness: str = 'cached', **extra) -> dict:
        tool = 'get_moodle_changes'
        try:
            p = dict(scope=scope, freshness=freshness)
            self._arguments(p, extra)
            return self._read(tool, 'changes', p)
        except (InvalidArguments, contract.ContractError):
            return self._error(tool, 'invalid_arguments')
        except Exception as exc:
            logger.warning('%s failed: %s', tool, type(exc).__name__)
            return self._error(tool, 'gateway_unavailable')

    def export_moodle_materials(self, bundle_ref: str | None = None,
                                format: str = 'original_package', **extra) -> dict:
        tool = 'export_moodle_materials'
        try:
            p = dict(bundle_ref=bundle_ref, format=format)
            self._arguments(p, extra, freshness=False)
            if not isinstance(bundle_ref, str) or not bundle_ref.strip() or format != 'original_package':
                raise InvalidArguments()
            resolved = self.core.resolve_bundle(bundle_ref, self.host['owner_ref'])
            if not resolved or any(resolved.get(k) != self.host[k] for k in ('owner_ref', 'account_ref', 'site_ref')):
                return self._error(tool, 'unknown_bundle')
            binding = self.host.get('delivery_binding')
            if not binding:
                return self._error(tool, 'destination_not_authorized')
            package = self.packager.build(resolved['bundle'], self.host['staging_dir'])
            # Single-part identity is its byte hash; multipart identity binds
            # the ordered part byte hashes and sizes.
            if not isinstance(package.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', package['sha256']) or type(package.get('bytes')) is not int or package['bytes'] < 0:
                raise ValueError('Verified package bytes required')
            # Legacy injected packagers have a single descriptor. Every real
            # part is independently published/read back under a unique journal.
            parts = package.get('parts') or [package]
            receipts = []; gaps = []; confirmed = []
            for number, part in enumerate(parts, 1):
                try:
                    receipt = self.publisher.publish(part['package_ref'], binding)
                except Exception:
                    receipt = {'status':'unknown'}  # Never resend uncertain parts.
                if not isinstance(receipt, dict): receipt = {'status':'unknown'}
                status = receipt.get('status')
                verified = receipt.get('sha256') == part['sha256'] and receipt.get('bytes') == part['bytes']
                if not verified:
                    status = 'unknown'; gaps.append(f'part_{number}:delivery_integrity_unverified')
                if status not in ('accepted', 'delivered', 'failed', 'unknown'): status = 'unknown'
                if receipt.get('detail') == 'receipt_missing_24h': gaps.append(f'part_{number}:receipt_missing_24h')
                if status == 'delivered': confirmed.append(number)
                else: gaps.append(f'part_{number}:delivery_'+status)
                if receipt.get('status') == 'unavailable': gaps.append('delivery_unavailable')
                receipts.append(dict(number=number, total=len(parts), label=f'{number}/{len(parts)}', status=status,
                    sha256=receipt.get('sha256'), bytes=receipt.get('bytes'), delivery_ref=receipt.get('delivery_ref')))
            # Acceptance acknowledges receipt of the export request only.
            # Once delivery starts, every part needs confirmation; a pending
            # or uncertain part keeps the whole delivery unknown.
            if all(r['status'] == 'accepted' for r in receipts):
                status = 'accepted'
            else:
                status = ('delivered' if len(confirmed) == len(parts) else
                          'failed' if any(r['status']=='failed' for r in receipts) else 'unknown')
            if status != 'delivered': gaps.append('delivery_'+status)
            handoffs = package.get('external_handoff', [])
            gaps.extend('original:'+g['sha256']+':external_handoff' for g in handoffs)
            public_receipt = dict(status=status, sha256=package['sha256'], bytes=package['bytes'],
                delivery_ref=receipts[0]['delivery_ref'] if len(parts) == 1 else None,
                parts=receipts, confirmed_parts=confirmed)
            local_package = {k:package[k] for k in ('package_ref','sha256','bytes')}
            local_package['status'] = 'local_ready'
            local_package['parts'] = [{k:p[k] for k in ('package_ref','sha256','bytes')} for p in parts]
            return self.respond(tool, 'ok' if status == 'delivered' and not handoffs else 'unknown', self._now().isoformat(),
                capability_outcome=('partial' if status == 'delivered' and handoffs else
                                    'ok' if status == 'delivered' else
                                    'running' if status == 'accepted' else 'unknown'),
                data=self._safe({'bundle_ref': bundle_ref, 'package':local_package,
                    'delivery': public_receipt, 'external_handoff':handoffs}),
                coverage_gaps=gaps, pending_count=sum(r['status']=='accepted' for r in receipts))
        except (InvalidArguments, contract.ContractError):
            return self._error(tool, 'invalid_arguments')
        except Exception:
            # Never retry a send after uncertain outcome, including an exception.
            return self.respond(tool, 'unknown', self._now().isoformat(),
                capability_outcome='unknown',
                coverage_gaps=['delivery_unknown'], data={'bundle_ref': self._safe(bundle_ref)})
