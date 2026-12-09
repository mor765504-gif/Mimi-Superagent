"""U20 host-bound delivery, using P6 finalization and the canonical P1/P3 ledger.

Bindings are issued by the host for an accepted U19 candidate. Browser data can
select a binding, never construct a command, grant, repository or host context.
No new database/migration: request_key == run_id == op_id is persisted by P1.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import json
import re
import subprocess
import sys
import threading
import time
from typing import Callable

from .contracts import CandidateRun, HostContext, Operation, EvidenceRecord, from_wire, to_wire
from .effects import ActionBinding, EffectPort, EffectRejected
from .integration import Integration
from .target_guard import TargetBusy


class DeliveryError(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code
        super().__init__(code)


@dataclass(frozen=True, kw_only=True)
class DeliveryBinding:
    task_id: str
    session_id: str
    run: CandidateRun
    integration: Integration
    port: EffectPort
    action_ref: str
    atomic_compare_and_swap: bool
    context_for: Callable[[dict], HostContext]
    operation_for: Callable[[CandidateRun, HostContext], Operation]
    authorize: Callable[[dict], bool]
    accepted: Callable[[dict], bool]
    # Host-only U09 lookup/preview adapter; checks owner/expiry on every call.
    artifacts: Callable[[str, dict, dict], dict]
    evidence: Callable[[dict], tuple]
    github: Callable[[str, dict], dict] | None = None
    mutex: object = field(default_factory=threading.RLock, compare=False, repr=False)

    def __post_init__(self):
        if (not self.task_id or not self.session_id or not self.run.combined_sha
                or self.atomic_compare_and_swap is not True
                or self.action_ref not in self.port.actions
                or not isinstance(self.integration, Integration)
                or not all(callable(fn) for fn in (self.context_for, self.operation_for,
                           self.authorize, self.accepted, self.artifacts, self.evidence))):
            raise ValueError('trusted candidate/finalizer/action/material bindings required')
        # Share exactly the producer's verified P6 object, not a copied candidate.
        if self.integration._runs.get(self.run.run_id) != self.run:
            raise ValueError('candidate must be issued by the bound Integration')
        if self.integration._port is not self.port:
            self.integration.bind_finalizer(self.port, self.operation_for, atomic_compare_and_swap=True)
        elif self.integration._operation_for != self.operation_for or not self.integration._atomic_compare_and_swap:
            raise ValueError('producer finalizer binding changed')


class DeliveryService:
    """Register call handlers behind U17's call(operation,payload,identity) port."""
    OPERATIONS = ('delivery.describe', 'delivery.execute', 'delivery.reconcile',
                  'delivery.artifacts', 'delivery.resolve_artifact', 'delivery.preview', 'delivery.runs',
                  'delivery.github_status', 'delivery.github_refresh')

    def __init__(self, bindings: tuple[DeliveryBinding, ...], *, clock=time.time):
        self.bindings = {b.task_id: b for b in bindings}
        if len(self.bindings) != len(bindings):
            raise ValueError('unique task bindings required')
        self.clock = clock

    def _binding(self, payload, identity):
        if (not isinstance(identity, dict) or identity.get('authenticated') is not True
                or not isinstance(identity.get('principal'), str) or not identity['principal']):
            raise DeliveryError(401, 'authenticated_host_identity_required')
        if not isinstance(payload, dict) or not isinstance(payload.get('task_id'), str):
            raise DeliveryError(400, 'task_id_required')
        binding = self.bindings.get(payload['task_id'])
        if binding is None:
            raise DeliveryError(404, 'delivery_binding_not_found')
        if (binding.session_id not in identity.get('allowed_sessions', [])
                or not binding.authorize(identity)):
            raise DeliveryError(403, 'delivery_forbidden')
        if payload.get('repo_id', binding.integration.repo_id) != binding.integration.repo_id:
            raise DeliveryError(403, 'repository_binding_mismatch')
        if payload.get('session_id', binding.session_id) != binding.session_id:
            raise DeliveryError(403, 'session_binding_mismatch')
        return binding

    def _context_operation(self, b, identity):
        ctx = b.context_for(identity)
        op = b.operation_for(b.run, ctx)
        action = b.port.actions[b.action_ref]
        if (not isinstance(ctx, HostContext) or not isinstance(op, Operation)
                or op.op_id != b.run.run_id or op.kind != b.action_ref
                or op.target_ref != action.target_ref or op.payload_digest != action.payload_digest
                or op.expected_target_version != b.run.target_sha or op.grant_ref != ctx.grant_ref
                or ctx.repo_id != b.integration.repo_id
                or ctx.controller_epoch != b.integration.controller_epoch):
            raise DeliveryError(403, 'finalizer_binding_mismatch')
        # Same issued Authority used by the actual EffectPort; no browser claims.
        if not b.port.adapter.authority.authentic(ctx):
            raise DeliveryError(403, 'unissued_host_context')
        return ctx, op

    def _view(self, b, state, *, refs=(), reason=None):
        action = b.port.actions[b.action_ref]
        try:
            observed = action.target_version()
        except (OSError, ValueError, subprocess.SubprocessError):
            observed = None
        # Evidence acceptance, launch, or a nominal receipt alone never means delivery.
        if state == 'SUCCEEDED' and (observed != b.run.combined_sha or not refs):
            state, reason = 'UNKNOWN', 'successful_receipt_without_matching_authoritative_readback'
        return dict(repo_id=b.integration.repo_id, task_id=b.task_id, session_id=b.session_id, run_id=b.run.run_id,
                    request_key=b.run.run_id, op_id=b.run.run_id, state=state,
                    target_ref=action.target_ref, action_ref=b.action_ref,
                    expected_version=b.run.target_sha, desired_version=b.run.combined_sha,
                    observed_version=observed, result_refs=list(refs), reason=reason,
                    observed_at=self.clock(), delivered=state == 'SUCCEEDED')

    def _validate_request(self, b, op, payload):
        required = dict(request_key=b.run.run_id, run_id=b.run.run_id, op_id=b.run.run_id,
                        target_ref=op.target_ref, action_ref=b.action_ref,
                        expected_target_version=b.run.target_sha)
        if any(payload.get(k) != v for k, v in required.items()):
            raise DeliveryError(409, 'delivery_request_binding_mismatch')

    def call(self, operation, payload, identity):
        if operation not in self.OPERATIONS:
            raise DeliveryError(400, 'unknown_delivery_operation')
        if operation == 'delivery.resolve_artifact':
            if not isinstance(payload, dict) or not isinstance(payload.get('output_ref'), str) or not payload['output_ref']:
                raise DeliveryError(400, 'output_ref_required')
            matches = []
            for candidate in self.bindings.values():
                try:
                    b = self._binding({'task_id': candidate.task_id}, identity)
                except DeliveryError as exc:
                    if exc.status in (403, 404):
                        continue
                    raise
                listing = b.artifacts('lookup', {'session_id': b.session_id, 'task_id': b.task_id,
                                                'run_id': b.run.run_id}, identity)
                for item in listing.get('items', []):
                    if item.get('output_ref') == payload['output_ref']:
                        matches.append({'task_id': b.task_id, 'item': item})
            if len(matches) != 1:
                raise DeliveryError(409 if matches else 404, 'artifact_reference_ambiguous' if matches else 'authorized_artifact_not_found')
            return matches[0]
        b = self._binding(payload, identity)
        if operation == 'delivery.artifacts':
            return b.artifacts('lookup', {'session_id': b.session_id, 'task_id': b.task_id,
                                         'run_id': b.run.run_id}, identity)
        if operation == 'delivery.preview':
            ref = payload.get('material_ref')
            if not isinstance(ref, dict):
                raise DeliveryError(400, 'material_ref_required')
            # Membership as well as U09 authorization: arbitrary local paths/URLs are never opened.
            authorized = b.artifacts('lookup', {'session_id': b.session_id, 'task_id': b.task_id,
                                               'run_id': b.run.run_id}, identity)
            if ref not in [a.get('material_ref') for a in authorized.get('items', [])]:
                raise DeliveryError(403, 'artifact_not_in_delivery')
            return b.artifacts('original', {'session_id': b.session_id, 'run_id': b.run.run_id, 'material_ref': ref}, identity)
        if operation == 'delivery.runs':
            return {'run_id': b.run.run_id, 'output_refs': list(b.run.output_refs),
                    'evidence': [to_wire(e) for e in b.evidence(identity)]}
        if operation.startswith('delivery.github_'):
            if b.github is None:
                raise DeliveryError(503, 'github_monitor_unconfigured')
            # Only readonly refresh/status operations are exposed; no merge/deploy port.
            return b.github('refresh' if operation.endswith('refresh') else 'status', identity)
        ctx, op = self._context_operation(b, identity)
        if operation != 'delivery.describe':
            self._validate_request(b, op, payload)
        # Serializes same-process clicks. P1 and the physical target lock persist
        # exclusion/recovery when this service is recreated or a reply is lost.
        with b.mutex:
            try:
                prior = b.port.adapter.operation(op.op_id)
                if prior is not None:
                    if any(getattr(prior, key) != getattr(op, key) for key in (
                            'kind', 'target_ref', 'payload_digest', 'expected_target_version',
                            'grant_ref', 'executor_ref')):
                        raise DeliveryError(409, 'canonical_operation_binding_changed')
                    if operation == 'delivery.describe':
                        return self._view(b, prior.state, refs=prior.result_refs)
                    # Every retry/restart/query follows exactly the same canonical ID.
                    receipt = b.port.reconcile(op.op_id)
                    return self._view(b, receipt.state, refs=receipt.result_refs, reason=receipt.reason)
                if operation == 'delivery.reconcile':
                    return self._view(b, 'NOT_STARTED', reason='no_canonical_operation')
                if operation == 'delivery.describe':
                    return self._view(b, 'READY' if b.accepted(identity) else 'NOT_READY')
                if not b.accepted(identity):
                    raise DeliveryError(409, 'candidate_not_accepted')
                receipt = b.integration.finalize_candidate(b.run.run_id, ctx)
                state = {'ok': 'SUCCEEDED', 'failed': 'FAILED', 'stale': 'STALE',
                         'denied': 'DENIED', 'blocked': 'BLOCKED', 'unknown': 'UNKNOWN'}[receipt.status]
                return self._view(b, state, refs=receipt.result_refs, reason=receipt.reason)
            except (OSError, ValueError, EffectRejected, TargetBusy) as exc:
                # A lost socket/driver response can follow acceptance. No new ID.
                return self._view(b, 'UNKNOWN', reason=type(exc).__name__ + ': reconcile_same_op_id')


def git_cas_action(*, name: str, target_ref: str, repo: Path, expected_sha: str,
                   desired_sha: str, receipt_root: Path, git: Path, ref='refs/heads/main') -> ActionBinding:
    """Concrete fixed Git sink for C0 isolated acceptance, never called at import.

    CAS is at the sink (update-ref <new> <old>), not a preflight-only check.
    C0 must supply an isolated target; this helper does no fetch/push/merge.
    """
    if (not all(re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', s) for s in (expected_sha, desired_sha))
            or not ref.startswith('refs/heads/') or any(c.isspace() for c in ref)
            or not repo.is_absolute() or not git.is_absolute() or not git.is_file()
            or not receipt_root.is_absolute()):
        raise ValueError('fixed isolated repository, Git binary, ref and full SHAs required')
    receipt_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = json.dumps(dict(repo=str(repo), git=str(git), ref=ref, old=expected_sha,
                             new=desired_sha, receipts=str(receipt_root)))
    # Git publishes the operation proof and target CAS in ONE ref transaction.
    # The separate receipt is advisory: a child/host may die before writing it.
    # An unreferenced proof blob (pre-CAS crash) is never execution evidence.
    script = '''import hashlib,json,os,pathlib,subprocess,sys
c=json.loads(sys.argv[1]); op=os.environ['P3_OP_ID']
proof={'op_id':op,'digest':os.environ['P3_PAYLOAD_DIGEST'],'ref':c['ref'],'old':c['old'],'new':c['new']}
proof_ref='refs/ui26-delivery/'+hashlib.sha256(op.encode()).hexdigest()
base=[c['git'],'-C',c['repo'],'-c','core.hooksPath=/dev/null']
blob=subprocess.run(base+['hash-object','-w','--stdin'],input=json.dumps(proof,sort_keys=True,separators=(',',':')),capture_output=True,text=True,check=True).stdout.strip()
transaction='start\\nupdate {} {} {}\\ncreate {} {}\\nprepare\\ncommit\\n'.format(c['ref'],c['new'],c['old'],proof_ref,blob)
r=subprocess.run(base+['update-ref','--stdin'],input=transaction,capture_output=True,text=True)
p=pathlib.Path(c['receipts'])/(hashlib.sha256(op.encode()).hexdigest()+'.json')
with p.open('x') as f:
 json.dump({'op_id':op,'digest':os.environ['P3_PAYLOAD_DIGEST'],'exit':r.returncode},f); f.flush(); os.fsync(f.fileno())
'''
    def version():
        result = subprocess.run([str(git), '-C', str(repo), 'rev-parse', '--verify', ref + '^{commit}'],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
        return result.stdout.strip()

    def readback(op):
        import hashlib
        if (op.kind != name or op.target_ref != target_ref
                or op.payload_digest != action.payload_digest
                or op.expected_target_version != expected_sha):
            raise ValueError('sink operation identity mismatch')
        path = receipt_root / (hashlib.sha256(op.op_id.encode()).hexdigest() + '.json')
        try:
            raw = json.loads(path.read_text()) if path.is_file() else None
        except json.JSONDecodeError:
            # A crash during the separate file write is recoverable only when
            # the native Git proof below establishes this exact operation.
            raw = None
        if raw is not None and (raw.get('op_id') != op.op_id or raw.get('digest') != op.payload_digest):
            raise ValueError('sink receipt identity mismatch')
        proof_ref = 'refs/ui26-delivery/' + hashlib.sha256(op.op_id.encode()).hexdigest()
        result = subprocess.run([str(git), '-C', str(repo), 'show-ref', '--verify', '--hash', proof_ref],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if result.returncode:
            # A matching SHA or a prepared blob alone cannot identify its writer.
            return ('FAILED', (str(path),)) if raw is not None and raw['exit'] != 0 else None
        oid = result.stdout.strip()
        proof = subprocess.run([str(git), '-C', str(repo), 'cat-file', 'blob', oid],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
        if json.loads(proof.stdout) != dict(op_id=op.op_id, digest=op.payload_digest,
                                          ref=ref, old=expected_sha, new=desired_sha):
            raise ValueError('sink Git proof identity mismatch')
        if raw is not None and raw['exit'] != 0:
            return None
        if version() != desired_sha:
            return None
        # This stable, op-bound Git ref remains locatable without a receipt file.
        return 'SUCCEEDED', (str(repo) + '#' + proof_ref + '@' + oid,)

    action = ActionBinding(name=name, target_ref=target_ref, cwd=repo,
                         argv=(sys.executable, '-c', script, config),
                         target_version=version, readback=readback,
                         binding_revision='git-cas:' + ref + ':' + expected_sha + ':' + desired_sha)
    return action


class DeliveryMaterials:
    """Concrete U09 AttachmentMaterials adapter; uses actual request_key API.

    requests_for(run_id,identity) resolves producer output_refs to already
    registered U09 request keys. It never uploads/copies or adopts a local path.
    """
    def __init__(self, materials, requests_for):
        if not callable(getattr(materials, 'call', None)) or not callable(requests_for):
            raise ValueError('real U09 service and host output-ref resolver required')
        self.materials, self.requests_for = materials, requests_for

    def call(self, operation, payload, identity):
        if operation not in ('lookup', 'original'):
            raise DeliveryError(400, 'unknown_material_read_operation')
        entries = self.requests_for(payload['run_id'], identity)
        items = []
        selected = None
        for entry in entries:
            key = entry['request_key']
            if not isinstance(key, str) or not key:
                raise DeliveryError(503, 'artifact_request_key_unbound')
            query = {'session_id': payload['session_id'], 'request_key': key}
            receipt = self.materials.call('lookup', query, identity)
            if receipt.get('status') not in ('registered', 'bound') or not receipt.get('material_ref'):
                raise DeliveryError(409, 'artifact_original_unavailable')
            ref = receipt['material_ref']
            items.append({'name': ref['original_name'], 'output_ref': entry['output_ref'],
                          'material_ref': ref})
            if operation == 'original' and ref == payload.get('material_ref'):
                selected = query
        if operation == 'lookup':
            return {'items': items}
        if selected is None:
            raise DeliveryError(403, 'artifact_not_in_delivery')
        # U09 rechecks owner/profile/session and bytes/hash at original read time.
        original = self.materials.call('original', selected, identity)
        if original.get('material_ref') != payload['material_ref']:
            raise DeliveryError(409, 'artifact_original_binding_changed')
        return original


class GithubMonitor:
    """Only the task card's existing GET /api/status + POST /api/refresh.

    request is a trusted JSON transport, e.g. partial(app.transport.request,
    'github_monitor'). Neither URL nor action comes from the browser.
    """
    def __init__(self, request):
        if not callable(request):
            raise ValueError('configured monitor JSON transport required')
        self.request = request

    def __call__(self, operation, identity):
        if operation == 'status':
            return self.request('/api/status', method='GET')
        if operation == 'refresh':
            return self.request('/api/refresh', method='POST')
        raise DeliveryError(400, 'unknown_monitor_read_operation')


def bind_accepted_candidate(*, acceptance, run_id: str, task_id: str, session_id: str,
                            attempt_id: str, port: EffectPort, action_ref: str,
                            context_for, operation_for, authorize, artifacts,
                            atomic_compare_and_swap: bool, github=None) -> DeliveryBinding:
    """Concrete consumer of U19 WorkshopAcceptance.context, without dispatching it.

    Call only with U19's same Integration instance and its issued CandidateRun.
    Every new execution checks fresh U19 state/accepted + native identities.
    """
    integration = acceptance.integration
    run = integration._runs.get(run_id)
    if run is None:
        raise ValueError('U19 producer CandidateRun must be restored before host registration')

    def current(identity):
        return acceptance.context(task_id, identity, attempt_id=attempt_id)

    def accepted(identity):
        view = current(identity)
        return (view.get('accepted') is True and view.get('state') == 'ACCEPTED'
                and view.get('run_id') == run.run_id
                and view.get('combined_sha') == run.combined_sha
                and view.get('target_sha') == run.target_sha)

    def evidence(identity):
        view = current(identity)
        if view.get('run_id') != run.run_id or view.get('combined_sha') != run.combined_sha:
            raise DeliveryError(409, 'acceptance_evidence_binding_changed')
        return tuple(from_wire(EvidenceRecord, record) for record in view['evidence'])

    return DeliveryBinding(task_id=task_id, session_id=session_id, run=run,
        integration=integration, port=port, action_ref=action_ref,
        atomic_compare_and_swap=atomic_compare_and_swap, context_for=context_for,
        operation_for=operation_for, authorize=authorize, accepted=accepted,
        artifacts=artifacts, github=github, evidence=evidence)
