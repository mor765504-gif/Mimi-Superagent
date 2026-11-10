"""Host-issued bindings; cooperative authorization, never same-UID isolation.

Only trusted Python host code calls bootstrap/bind_grant/confirm_exit/allow_successor.
None of these APIs is exposed by the socket protocol. Channel contexts are snapshots:
a controller change never upgrades an existing token or context.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import math
import secrets
import threading
import time
from .contracts import HostContext, HostClockSample, ResourceClaim, PAYLOADS, relative_path

@dataclass(frozen=True, kw_only=True)
class RepoBinding:
    repo_id: str
    root: Path
    resources: tuple[ResourceClaim, ...] = ()
    def __post_init__(self):
        if not self.repo_id or not isinstance(self.root,Path) or not self.root.is_absolute() or not self.root.is_dir():
            raise ValueError('repository requires existing host-bound absolute directory')
        object.__setattr__(self,'resources',tuple(self.resources))
        if any(not isinstance(r,ResourceClaim) or r.resource_id.startswith('path:') for r in self.resources):
            raise ValueError('invalid host resource binding')
        if len({r.resource_id for r in self.resources})!=len(self.resources):
            raise ValueError('duplicate host resource')

@dataclass(frozen=True, kw_only=True)
class Grant:
    grant_ref: str
    principal_ref: str
    repo_id: str
    actions: tuple[str, ...]
    task_ids: tuple[str, ...] = ()
    resource_ids: tuple[str, ...] = ()
    attempt_ids: tuple[str, ...] = ()
    operation_ids: tuple[str, ...] = ()
    expires_at: float | None = None
    def __post_init__(self):
        for name in ('actions','task_ids','resource_ids','attempt_ids','operation_ids'):
            object.__setattr__(self,name,tuple(getattr(self,name)))
            if any(not isinstance(x,str) or not x for x in getattr(self,name)): raise ValueError('invalid grant scope')
        if not all((self.grant_ref,self.principal_ref,self.repo_id)) or set(self.actions)-PAYLOADS.keys():
            raise ValueError('invalid named grant')
        if self.expires_at is not None and (type(self.expires_at) not in (float,int) or not math.isfinite(self.expires_at)):
            raise ValueError('invalid grant expiry')

@dataclass(frozen=True, kw_only=True)
class PrincipalBinding:
    principal_ref: str
    role: str
    repo_id: str
    grant_ref: str | None = None
    controller_epoch: int | None = None

@dataclass(frozen=True, kw_only=True)
class AcceptanceGate:
    acceptance_ref: str
    candidate_sha: str
    target_sha: str
    environment_ref: str
    dependency_digest: str
    fixture_digest: str
    assertion_digest: str
    command_ref: str
    trusted_producers: tuple[str, ...]
    def __post_init__(self):
        object.__setattr__(self,'trusted_producers',tuple(self.trusted_producers))
        if not self.trusted_producers: raise ValueError('independent producer required')

class Authority:
    def __init__(self, repos, principals, grants=(), acceptance_gates=(), enforcement_mode='ADVISORY', *, clock=None):
        if enforcement_mode not in ('OBSERVE_ONLY','ADVISORY'):
            raise ValueError('P1 does not certify ENFORCED')
        repos,principals,grants,acceptance_gates=map(tuple,(repos,principals,grants,acceptance_gates))
        self.repos={r.repo_id:r for r in repos}
        self.principals={p.principal_ref:p for p in principals}
        self.grants={g.grant_ref:g for g in grants}
        self.gates={g.acceptance_ref:g for g in acceptance_gates}
        if any(len(xs)!=len(mapping) for xs,mapping in ((repos,self.repos),(principals,self.principals),(grants,self.grants),(acceptance_gates,self.gates))):
            raise ValueError('duplicate host binding')
        for p in principals:
            if p.role not in ('C0','C1','WORKER','EXECUTOR','LUNA','READ_ONLY') or p.repo_id not in self.repos:
                raise ValueError('invalid host principal')
        self.enforcement_mode=enforcement_mode
        self._clock=clock
        self._contexts=[]
        self._channels={}
        self._launch_check=None
        self._bootstrap=None
        self._successors={}
        self._exits={}
        self._lock=threading.RLock()
        for grant in grants: self._validate_grant(grant)
    def bootstrap(self, controller_principal, controller_epoch=1):
        with self._lock:
            if self._bootstrap is not None: raise RuntimeError('already bootstrapped; use fenced successor activation')
            p=self.principals.get(controller_principal)
            if p is None or p.role!='C0' or type(controller_epoch) is not int or controller_epoch<1:
                raise ValueError('invalid bootstrap controller')
            self._bootstrap=(controller_principal,controller_epoch)
            return self.issue_context(controller_principal)
    def clock(self) -> HostClockSample:
        if self._clock is not None:
            sample=self._clock()
            if not isinstance(sample,HostClockSample): raise ValueError('typed host clock required')
            return sample
        from .supervisor import boot_identity
        import subprocess
        try: boot_id=boot_identity()
        except (OSError,RuntimeError,subprocess.SubprocessError) as exc:
            raise ValueError('host boot identity unavailable') from exc
        return HostClockSample(wall_time=time.time(),monotonic_time=time.monotonic(),boot_id=boot_id)
    def _validate_grant(self,grant):
        if not isinstance(grant,Grant): raise ValueError('typed host grant required')
        p=self.principals.get(grant.principal_ref)
        if p is None or p.repo_id!=grant.repo_id: raise ValueError('grant principal/repository mismatch')
    def bind_grant(self, grant):
        with self._lock:
            self._validate_grant(grant)
            self.grants[grant.grant_ref]=grant
    def issue_context(self, principal_ref):
        with self._lock:
            p=self.principals[principal_ref]
            epoch=p.controller_epoch
            if p.role=='C0' and self._bootstrap and self._bootstrap[0]==principal_ref: epoch=self._bootstrap[1]
            ctx=HostContext(principal_ref=p.principal_ref,role=p.role,controller_epoch=epoch,grant_ref=p.grant_ref,repo_id=p.repo_id)
            self._contexts.append(ctx)
            return ctx
    def bind_channel(self, principal_ref):
        with self._lock:
            token=secrets.token_urlsafe(32)
            self._channels[token]=self.issue_context(principal_ref)
            return token
    def resolve_channel(self, token):
        with self._lock:
            if not isinstance(token,str) or token not in self._channels: raise ValueError('unbound channel')
            return self._channels[token]
    def authentic(self,ctx):
        if not any(ctx is issued for issued in self._contexts): return False
        p=self.principals.get(ctx.principal_ref)
        return p is not None and (ctx.role,ctx.repo_id,ctx.grant_ref)==(p.role,p.repo_id,p.grant_ref)
    def grant(self,grant_ref,principal_ref,repo_id,action):
        g=self.grants.get(grant_ref)
        if (g is None or (g.principal_ref,g.repo_id)!=(principal_ref,repo_id) or action not in g.actions
                or (g.expires_at is not None and g.expires_at<=time.time())):
            raise PermissionError('missing, revoked or expired host grant')
        return g
    def authorize(self,request,ctx,epoch,controller):
        if not self.authentic(ctx): return ('denied','unissued host identity')
        if self.enforcement_mode=='OBSERVE_ONLY': return ('denied','observe-only surface')
        if ctx.role=='C0':
            if ctx.controller_epoch!=epoch or ctx.principal_ref!=controller: return ('stale','retired controller binding')
            return None
        allowed={'C1':set(PAYLOADS)-{'prepare_handoff','activate_successor','set_capacity'},
                 'WORKER':{'transition','append_observation'},
                 'EXECUTOR':{'transition','settle_operation','release_resources','append_observation'},
                 'LUNA':{'record_evidence','append_observation'},'READ_ONLY':set()}
        if request.action not in allowed.get(ctx.role,set()): return ('denied','role cannot perform named action')
        try: self.grant(ctx.grant_ref,ctx.principal_ref,ctx.repo_id,request.action)
        except PermissionError as exc: return ('denied',str(exc))
        return None
    def check_launch_authority(self, ctx):
        """Called under _lock through the first physical launch, never settlement."""
        if self._launch_check is None:
            raise PermissionError('durable launch authority is not bound')
        self._launch_check(ctx)
    def check_scope(self,ctx,action,*,task_id=None,attempt_id=None,op_id=None,resource_ids=()):
        if ctx.role=='C0': return
        g=self.grant(ctx.grant_ref,ctx.principal_ref,ctx.repo_id,action)
        if task_id is not None and task_id not in g.task_ids and (attempt_id is None or attempt_id not in g.attempt_ids):
            raise PermissionError('task outside host grant')
        if op_id is not None and op_id not in g.operation_ids: raise PermissionError('operation outside host grant')
        if any(r not in g.resource_ids for r in resource_ids): raise PermissionError('resource outside host grant')
    def check_resources(self,ctx,action,claims):
        if ctx.role=='C0': return
        g=self.grant(ctx.grant_ref,ctx.principal_ref,ctx.repo_id,action)
        for c in claims:
            if c.resource_id.startswith('path:'):
                path=self.canonical_path(ctx.repo_id,c.resource_id[5:])
                allowed=[self.canonical_path(ctx.repo_id,r[5:]) for r in g.resource_ids if r.startswith('path:')]
                if not any(a=='.' or path==a or path.startswith(a.rstrip('/')+'/') for a in allowed):
                    raise PermissionError('code path outside host grant')
            elif c.resource_id not in g.resource_ids:
                raise PermissionError('resource outside host grant')
    def canonical_path(self,repo_id,path):
        root=self.repos[repo_id].root.resolve()
        try: resolved=(root/relative_path(path)).resolve(strict=False)
        except (OSError,RuntimeError) as exc: raise ValueError('unresolvable repository path') from exc
        if not resolved.is_relative_to(root): raise ValueError('symlink escapes bound repository')
        return resolved.relative_to(root).as_posix()
    def resource(self,repo_id,claim):
        if claim.resource_id.startswith('path:'):
            if claim.scope!=repo_id: raise ValueError('cross-repository path claim')
            return ResourceClaim(resource_id='path:'+self.canonical_path(repo_id,claim.resource_id[5:]),mode=claim.mode,scope=repo_id,generation=claim.generation)
        resources=self.repos[repo_id].resources
        host=next((r for r in resources if r.resource_id==claim.resource_id),None)
        if host is None or claim.scope!=host.scope or claim.generation!=host.generation:
            raise ValueError('resource not host-bound')
        if host.mode=='exclusive' and claim.mode!='exclusive': raise ValueError('cannot weaken host resource lock')
        return claim
    def confirm_exit(self,owner_ref,receipt_ref):
        """Host executor's verified stop/readback; a model result_ref alone is insufficient."""
        if not isinstance(owner_ref,str) or not receipt_ref: raise ValueError('verified receipt required')
        with self._lock: self._exits[owner_ref]=receipt_ref
    def exit_receipt(self,owner_ref): return self._exits.get(owner_ref)
    def allow_successor(self, checkpoint_id, new_principal, sink_epoch):
        if new_principal not in self.principals or self.principals[new_principal].role!='C0':
            raise ValueError('successor must be host-bound C0')
        with self._lock: self._successors[checkpoint_id]=(new_principal,sink_epoch)
    def successor_ready(self,checkpoint_id,new_principal,epoch):
        return self._successors.get(checkpoint_id)==(new_principal,epoch)
    def activate(self,principal,epoch):
        with self._lock: self._bootstrap=(principal,epoch)
