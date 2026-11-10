"""Short single-writer transactions for parallel-control/v1.

No process spawning, effect execution, SQL-from-JSON, model calls or production I/O.
The host-only authority is independent of persisted attempt/operation generations.
"""
from __future__ import annotations
from dataclasses import replace
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid
from .authority import Authority
from .contracts import *


def _json(value):
    return json.dumps(to_wire(value),sort_keys=True,separators=(',',':'),allow_nan=False)

class Rejection(Exception):
    def __init__(self,status,reason): self.status,self.reason=status,reason

class Store:
    def __init__(self,state_root: Path,authority: Authority):
        if not isinstance(state_root,Path) or not state_root.is_absolute() or not isinstance(authority,Authority):
            raise ValueError('explicit host state root and Authority required')
        if authority._bootstrap is None: raise ValueError('host must bootstrap controller before opening store')
        if state_root.is_symlink(): raise ValueError('state root cannot be a symlink')
        state_root.mkdir(mode=0o700,exist_ok=True)
        state_root.chmod(0o700)
        self.root,self.authority=state_root,authority
        self._lock=threading.RLock(); self._pid=os.getpid(); self._closed=False; self._db=None; self._lock_fd=None
        try:
            flags=os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW
            self._lock_fd=os.open(state_root/'writer.lock',flags,0o600)
            os.fchmod(self._lock_fd,0o600)
            try: fcntl.flock(self._lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as exc: raise RuntimeError('another control writer owns this state root') from exc
            database=state_root/'state.sqlite3'
            fd=os.open(database,flags,0o600); os.fchmod(fd,0o600); os.close(fd)
            self._db=sqlite3.connect(database,isolation_level=None,check_same_thread=False,timeout=2)
            self._db.row_factory=sqlite3.Row
            if self._db.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise RuntimeError('state integrity check failed')
            version=self._db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0,1,2): raise RuntimeError('unsupported state schema; stop writing')
            if version==0:
                if self._db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise RuntimeError('unrecognized existing database; refuse replacement')
                schema=Path(__file__).with_name('schema.sql').read_text()
                principal,epoch=authority._bootstrap
                try:
                    self._db.executescript('BEGIN IMMEDIATE;\n'+schema)
                    self._db.execute('INSERT INTO metadata VALUES(1,0,?,?,?,3,1,0)',(epoch,principal,'ACTIVE'))
                    self._issue_lease(authority.principals[principal].repo_id,principal,epoch)
                    self._db.execute('COMMIT')
                except Exception:
                    if self._db.in_transaction: self._db.execute('ROLLBACK')
                    raise
            elif version==1:
                # Migration preserves v1 state and events, and deliberately grants no lease.
                try:
                    self._db.execute('BEGIN IMMEDIATE')
                    self._db.execute('ALTER TABLE metadata ADD COLUMN new_writes_stopped INTEGER NOT NULL DEFAULT 0')
                    self._db.execute('CREATE TABLE controller_leases (repo_id TEXT PRIMARY KEY, body TEXT NOT NULL, last_wall REAL NOT NULL, last_monotonic REAL NOT NULL)')
                    self._db.execute('PRAGMA user_version=2')
                    self._db.execute('COMMIT')
                except Exception:
                    if self._db.in_transaction: self._db.execute('ROLLBACK')
                    raise
            self._db.execute('PRAGMA journal_mode=DELETE')
            self._db.execute('PRAGMA synchronous=FULL')
            self._db.execute('PRAGMA foreign_keys=ON')
            meta=self._meta()
            # Validate the complete persisted event stream before admitting new writes.
            # Reading through a cursor bounds memory without silently capping validation.
            for row in self._db.execute('SELECT seq,body FROM events ORDER BY seq'):
                try:
                    event=from_wire(Event,json.loads(row['body']))
                    if event.seq!=row['seq'] or event.seq<1:
                        raise ValueError('event sequence does not match persisted row')
                except (ValueError,TypeError) as exc:
                    raise RuntimeError('invalid persisted event; state preserved, writes disabled') from exc
            # Fail closed on missing tables/invalid persisted typed bodies. Never clear them.
            for repo in authority.repos: self.snapshot(repo)
            authority.activate(meta['controller_principal'],meta['controller_epoch'])
            authority._launch_check=self.check_launch_authority
        except Exception:
            self.close()
            raise
    def checkpoint(self,checkpoint_id,repo_id):
        with self._lock:
            self._alive()
            if repo_id not in self.authority.repos: raise ValueError('unbound repository')
            row=self._db.execute('SELECT repo_id,body FROM checkpoints WHERE checkpoint_id=?',(checkpoint_id,)).fetchone()
            if row is None or row['repo_id']!=repo_id: raise ValueError('unknown or cross-repository checkpoint')
            return from_wire(Checkpoint,json.loads(row['body']))
    def _through_seq(self):
        return self._db.execute('SELECT COALESCE(MAX(seq),0) FROM events').fetchone()[0]
    def handoff_state(self,repo_id):
        with self._lock:
            self._alive()
            self.snapshot(repo_id); m=self._meta()
            valid=self.check_controller_lease(repo_id,m['controller_principal'],m['controller_epoch'])
            m=self._meta()
            row=self._db.execute('SELECT checkpoint_id FROM checkpoints WHERE repo_id=? AND expected_epoch=? ORDER BY rowid DESC LIMIT 1',(repo_id,m['controller_epoch'])).fetchone()
            return HandoffState(view=self.snapshot(repo_id),through_seq=self._through_seq(),principal_ref=m['controller_principal'],
                controller_state=m['controller_state'],checkpoint=self.checkpoint(row['checkpoint_id'],repo_id) if row else None,
                lease=self.lease(repo_id),new_writes_allowed=valid.status=='ok' and m['controller_state']=='ACTIVE' and not m['new_writes_stopped'])
    def lease(self,repo_id):
        with self._lock:
            self._alive()
            if repo_id not in self.authority.repos: raise ValueError('unbound repository')
            row=self._db.execute('SELECT body FROM controller_leases WHERE repo_id=?',(repo_id,)).fetchone()
            return from_wire(Lease,json.loads(row['body'])) if row else None
    def _issue_lease(self,repo_id,principal,epoch,*,sample=None):
        sample=sample if sample is not None else self.authority.clock()
        lease=Lease(repo_id=repo_id,principal_ref=principal,controller_epoch=epoch,
            issued_at=sample.wall_time,expires_at=sample.wall_time+60,
            issued_monotonic=sample.monotonic_time,expires_monotonic=sample.monotonic_time+60,boot_id=sample.boot_id)
        self._db.execute('INSERT INTO controller_leases VALUES(?,?,?,?) ON CONFLICT(repo_id) DO UPDATE SET body=excluded.body,last_wall=excluded.last_wall,last_monotonic=excluded.last_monotonic',
            (repo_id,_json(lease),sample.wall_time,sample.monotonic_time))
        return lease
    def _host_event(self,repo_id,event_type,payload):
        meta=self._meta(); ident='host-'+uuid.uuid4().hex
        seq=self._db.execute('INSERT INTO events(repo_id,body) VALUES(?,?)',(repo_id,'{}')).lastrowid
        event=Event(event_id=ident,seq=seq,event_type=event_type,occurred_at=None,observed_at=time.time(),controller_epoch=meta['controller_epoch'],payload_ref=ident)
        self._db.execute('UPDATE events SET body=? WHERE seq=?',(_json(event),seq))
        self._db.execute('UPDATE metadata SET revision=revision+1 WHERE singleton=1')
        self._db.execute('INSERT INTO requests VALUES(?,?,?,?,?)',(ident,'host',_json(ControlResult(status='ok',revision=meta['revision']+1,data=payload)),repo_id,_json({'action':event_type,'payload':payload})))
    def _controller_matches(self,repo_id,principal,epoch):
        if type(repo_id) is not str or type(principal) is not str or type(epoch) is not int: return False
        m=self._meta(); p=self.authority.principals.get(principal)
        return (p is not None and p.role=='C0' and p.repo_id==repo_id
            and (m['controller_principal'],m['controller_epoch'])==(principal,epoch))
    @staticmethod
    def _lease_reason(lease, row, sample):
        return (lease.invalid_reason or
            ('host boot changed' if sample.boot_id!=lease.boot_id else
             'host clock moved backward' if sample.wall_time<row['last_wall'] or sample.monotonic_time<row['last_monotonic'] else
             'controller lease expired' if sample.wall_time>=lease.expires_at or sample.monotonic_time>=lease.expires_monotonic else None))

    def check_launch_authority(self, ctx):
        """Read current durable authority while the sink holds Authority._lock.

        Mutations take Store._lock then Authority._lock. A separate read-only
        connection avoids taking Store._lock in the reverse order or sharing the
        writer connection with an executor. Close its snapshot before Popen, but
        keep the authority lock through Popen so stop/activation cannot overtake.
        Copied authorities retain the existing ADVISORY cross-process limitation.
        """
        if self._closed:
            raise PermissionError('control store is closed')
        db=None
        try:
            db=sqlite3.connect((self.root/'state.sqlite3').as_uri()+'?mode=ro', uri=True, timeout=2)
            db.row_factory=sqlite3.Row
            db.execute('BEGIN')
            m=db.execute('SELECT * FROM metadata WHERE singleton=1').fetchone()
            row=db.execute('SELECT body,last_wall,last_monotonic FROM controller_leases WHERE repo_id=?',(ctx.repo_id,)).fetchone()
            if m is None or (m['controller_principal'],m['controller_epoch'])!=self.authority._bootstrap:
                raise PermissionError('durable controller authority changed')
            if m['controller_state']!='ACTIVE' or m['new_writes_stopped']:
                raise PermissionError('controller new writes are stopped or draining')
            if row is None:
                raise PermissionError('no durable controller lease')
            lease=from_wire(Lease,json.loads(row['body']))
            if (lease.principal_ref,lease.controller_epoch)!=(m['controller_principal'],m['controller_epoch']):
                raise PermissionError('durable lease binding mismatch')
            reason=self._lease_reason(lease,row,self.authority.clock())
            if reason:
                raise PermissionError(reason)
        except (sqlite3.DatabaseError,ValueError,TypeError) as exc:
            raise PermissionError('durable launch authority unavailable') from exc
        finally:
            if db is not None: db.close()

    def check_controller_lease(self,repo_id,principal_ref,expected_epoch):
        with self._lock:
            self._alive()
            def result(status,reason=None): return ControlResult(status=status,revision=self._meta()['revision'],data={},reason=reason)
            if not self._controller_matches(repo_id,principal_ref,expected_epoch): return result('stale','retired or cross-repository controller')
            lease=self.lease(repo_id)
            if lease is None: return result('stale','no controller lease; host reconciliation required')
            if (lease.principal_ref,lease.controller_epoch)!=(principal_ref,expected_epoch): return result('stale','lease binding mismatch')
            if lease.invalid_reason: return result('stale',lease.invalid_reason)
            row=self._db.execute('SELECT last_wall,last_monotonic FROM controller_leases WHERE repo_id=?',(repo_id,)).fetchone()
            try:
                sample=self.authority.clock()
                reason=self._lease_reason(lease,row,sample)
            except ValueError:
                reason='invalid host clock sample'; sample=None
            try:
                self._db.execute('BEGIN IMMEDIATE')
                if reason:
                    lease=replace(lease,invalid_reason=reason)
                    self._db.execute('UPDATE controller_leases SET body=? WHERE repo_id=?',(_json(lease),repo_id))
                    self._host_event(repo_id,'controller_lease_invalidated',{'lease':lease,'clock_sample':sample})
                else:
                    self._db.execute('UPDATE controller_leases SET last_wall=?,last_monotonic=? WHERE repo_id=?',(sample.wall_time,sample.monotonic_time,repo_id))
                self._db.execute('COMMIT')
            except sqlite3.DatabaseError:
                if self._db.in_transaction: self._db.execute('ROLLBACK')
                return result('failed','lease observation transaction failed')
            return result('stale',reason) if reason else result('ok')
    def _host_change(self,host_authority,repo_id,action,mutate):
        with self._lock,self.authority._lock:
            self._alive()
            def result(status,reason): return ControlResult(status=status,revision=self._meta()['revision'],data={},reason=reason)
            if host_authority is not self.authority: return result('denied','host Authority object identity required')
            if self.authority.enforcement_mode=='OBSERVE_ONLY': return result('denied','observe-only surface')
            if repo_id not in self.authority.repos: return result('denied','unbound repository')
            try:
                self._db.execute('BEGIN IMMEDIATE')
                data=mutate(self._meta())
                self._host_event(repo_id,action,data)
                reply=ControlResult(status='ok',revision=self._meta()['revision'],data=freeze(to_wire(data)))
                self._db.execute('COMMIT')
                if action=='activate_successor':
                    m=self._meta(); self.authority.activate(m['controller_principal'],m['controller_epoch'])
                return reply
            except Exception as exc:
                if self._db.in_transaction: self._db.execute('ROLLBACK')
                if isinstance(exc,Rejection): return result(exc.status,exc.reason)
                if isinstance(exc,(ValueError,PermissionError)): return result('denied',str(exc))
                if isinstance(exc,sqlite3.DatabaseError): return result('failed','host transaction failed; no mutation committed')
                raise
    def renew_controller_lease(self,repo_id,principal_ref,expected_epoch,*,host_authority):
        with self._lock:
            if host_authority is not self.authority: return ControlResult(status='denied',revision=self._meta()['revision'],data={},reason='host Authority object identity required')
            checked=self.check_controller_lease(repo_id,principal_ref,expected_epoch)
            if checked.status!='ok': return checked
            def mutate(m):
                # Extend from the same host sample that was validated, without a second
                # clock read that could accidentally revive a lease across boot/expiry.
                row=self._db.execute('SELECT last_wall,last_monotonic FROM controller_leases WHERE repo_id=?',(repo_id,)).fetchone()
                sample=HostClockSample(wall_time=row['last_wall'],monotonic_time=row['last_monotonic'],boot_id=self.lease(repo_id).boot_id)
                return {'lease':self._issue_lease(repo_id,principal_ref,expected_epoch,sample=sample)}
            return self._host_change(host_authority,repo_id,'renew_controller_lease',mutate)
    def stop_controller_writes(self,repo_id,principal_ref,expected_epoch,*,host_authority):
        def mutate(m):
            if not self._controller_matches(repo_id,principal_ref,expected_epoch): raise Rejection('stale','retired controller binding')
            self._db.execute('UPDATE metadata SET new_writes_stopped=1 WHERE singleton=1')
            return {'new_writes_allowed':False}
        return self._host_change(host_authority,repo_id,'stop_controller_writes',mutate)
    def _handoff_cas(self,repo_id,expected_epoch,expected_revision,through_seq):
        m=self._meta()
        if type(expected_revision) is not int or type(through_seq) is not int: raise Rejection('denied','integer revision and watermark required')
        if not self._controller_matches(repo_id,m['controller_principal'],expected_epoch): raise Rejection('stale','controller epoch/repository changed')
        if m['revision']!=expected_revision or self._through_seq()!=through_seq: raise Rejection('stale','state revision or event watermark changed')
    def prepare_reconciled_handoff(self,repo_id,checkpoint_id,new_principal,*,expected_epoch,expected_revision,through_seq,host_authority):
        def mutate(m):
            self._handoff_cas(repo_id,expected_epoch,expected_revision,through_seq)
            checkpoint=self._prepare_checkpoint(repo_id,checkpoint_id,new_principal,m)
            return {'checkpoint':checkpoint}
        return self._host_change(host_authority,repo_id,'prepare_handoff',mutate)
    def activate_reconciled_successor(self,repo_id,checkpoint_id,expected_epoch,new_principal,*,expected_revision,through_seq,host_authority):
        def mutate(m):
            self._handoff_cas(repo_id,expected_epoch,expected_revision,through_seq)
            row=self._db.execute('SELECT * FROM checkpoints WHERE checkpoint_id=?',(checkpoint_id,)).fetchone()
            if row is None or (row['repo_id'],row['new_principal'],row['expected_epoch'])!=(repo_id,new_principal,expected_epoch):
                raise Rejection('denied','checkpoint/epoch/successor mismatch')
            self._successor(repo_id,new_principal,m)
            checkpoint=self.checkpoint(checkpoint_id,repo_id)
            if checkpoint.through_seq>through_seq or checkpoint.state_revision>expected_revision: raise Rejection('stale','checkpoint not caught up')
            if m['controller_state']!='DRAINING': raise Rejection('stale','controller CAS no longer valid')
            if not self.authority.successor_ready(checkpoint_id,new_principal,expected_epoch+1): raise Rejection('blocked','host sink reconciliation not confirmed')
            if any(op.state in ('ACCEPTED','RUNNING','UNKNOWN') for op in self.snapshot(repo_id).operations):
                raise Rejection('blocked','accepted or unknown operation requires reconciliation before new write authority')
            changed=self._db.execute("UPDATE metadata SET controller_epoch=?,controller_principal=?,controller_state='ACTIVE',new_writes_stopped=0 WHERE singleton=1 AND controller_epoch=? AND revision=? AND controller_state='DRAINING'",(expected_epoch+1,new_principal,expected_epoch,expected_revision)).rowcount
            if changed!=1: raise Rejection('stale','successor CAS lost')
            lease=self._issue_lease(repo_id,new_principal,expected_epoch+1)
            return {'lease':lease,'controller_epoch':expected_epoch+1,'principal_ref':new_principal}
        return self._host_change(host_authority,repo_id,'activate_successor',mutate)
    def _successor(self,repo,new_principal,meta):
        principal=self.authority.principals.get(new_principal)
        if principal is None or principal.role!='C0' or principal.repo_id!=repo or new_principal==meta['controller_principal']:
            raise Rejection('denied','invalid host successor')
    def _prepare_checkpoint(self,repo,checkpoint_id,new_principal,meta):
        self._successor(repo,new_principal,meta)
        if not isinstance(checkpoint_id,str) or not checkpoint_id: raise Rejection('denied','checkpoint ID required')
        prior=self._db.execute('SELECT * FROM checkpoints WHERE checkpoint_id=?',(checkpoint_id,)).fetchone()
        if prior:
            if (prior['repo_id'],prior['new_principal'],prior['expected_epoch'])!=(repo,new_principal,meta['controller_epoch']):
                raise Rejection('denied','checkpoint binding changed')
            return self.checkpoint(checkpoint_id,repo)
        if meta['controller_state']!='ACTIVE': raise Rejection('blocked','handoff already in progress')
        view=self.snapshot(repo)
        checkpoint=Checkpoint(checkpoint_id=checkpoint_id,through_seq=self._through_seq()+1,state_revision=meta['revision']+1,
            git_refs=tuple(t.spec.base_sha for t in view.tasks),attempts=view.attempts,operations=view.operations,claims=view.claims,
            decision_refs=view.decision_refs,auth_refs=tuple(sorted({r for t in view.tasks for r in t.spec.auth_refs})),
            blockers=view.blockers,ready_refs=tuple(t.spec.task_id for t in view.tasks if t.state=='READY'))
        self._db.execute('INSERT INTO checkpoints VALUES(?,?,?,?,?)',(checkpoint_id,repo,new_principal,meta['controller_epoch'],_json(checkpoint)))
        self._db.execute("UPDATE metadata SET controller_state='DRAINING' WHERE singleton=1")
        return checkpoint

    def _alive(self):
        if self._closed or os.getpid()!=self._pid: raise RuntimeError('store writer is closed or belongs to another process')
    def close(self):
        with self._lock:
            if self._closed: return
            self._closed=True
            if self._db is not None: self._db.close()
            if self._lock_fd is not None:
                fcntl.flock(self._lock_fd,fcntl.LOCK_UN); os.close(self._lock_fd)
    def _meta(self):
        row=self._db.execute('SELECT * FROM metadata WHERE singleton=1').fetchone()
        if row is None: raise RuntimeError('missing controller metadata')
        return row
    def _get(self,table,key,identity,kind,repo_id):
        row=self._db.execute(f'SELECT repo_id,body FROM {table} WHERE {key}=?',(identity,)).fetchone()
        if row is None: raise Rejection('blocked','unknown entity')
        if row['repo_id']!=repo_id: raise Rejection('denied','cross-repository entity')
        return from_wire(kind,json.loads(row['body']))
    def _put(self,table,key,identity,repo_id,value):
        self._db.execute(f'INSERT INTO {table}({key},repo_id,body) VALUES(?,?,?) ON CONFLICT({key}) DO UPDATE SET body=excluded.body',
                         (identity,repo_id,_json(value)))
    def snapshot(self,repo_id: str) -> StateView:
        with self._lock:
            self._alive()
            if repo_id not in self.authority.repos: raise ValueError('unbound repository')
            meta=self._meta()
            def rows(table,kind):
                return tuple(from_wire(kind,json.loads(r['body'])) for r in self._db.execute(f'SELECT body FROM {table} WHERE repo_id=? ORDER BY rowid',(repo_id,)))
            tasks=rows('tasks',TaskRecord)
            refs=tuple(sorted({r for t in tasks for r in t.spec.decision_refs}))
            return StateView(repo_id=repo_id,revision=meta['revision'],controller_epoch=meta['controller_epoch'],
                             tasks=tasks,attempts=rows('attempts',Attempt),operations=rows('operations',Operation),
                             claims=rows('claims',ClaimRecord),evidence=rows('evidence',EvidenceRecord),
                             decision_refs=refs,decisions=refs,
                             blockers=tuple(t.spec.task_id for t in tasks if t.state in ('BLOCKED','CANCEL_REQUESTED')),
                             capacity=meta['capacity'],integration_slots=meta['integration_slots'])
    def events(self,after_seq: int,limit: int,*,repo_id=None) -> list[Event]:
        with self._lock:
            self._alive()
            if type(after_seq) is not int or after_seq<0 or type(limit) is not int or not 1<=limit<=1000:
                raise ValueError('invalid event cursor or limit')
            if repo_id is None:
                rows=self._db.execute('SELECT body FROM events WHERE seq>? ORDER BY seq LIMIT ?',(after_seq,limit))
            else:
                if repo_id not in self.authority.repos: raise ValueError('unbound repository')
                rows=self._db.execute('SELECT body FROM events WHERE seq>? AND repo_id=? ORDER BY seq LIMIT ?',(after_seq,repo_id,limit))
            return [from_wire(Event,json.loads(r['body'])) for r in rows]
    def event_payload(self,payload_ref: str,repo_id: str):
        """Named read projection of canonical replay payload or evidence, never a second ledger."""
        with self._lock:
            self._alive()
            if repo_id not in self.authority.repos or not isinstance(payload_ref,str): raise ValueError('invalid payload reference')
            row=self._db.execute('SELECT repo_id,payload FROM requests WHERE request_id=?',(payload_ref,)).fetchone()
            if row:
                if row['repo_id']!=repo_id: raise ValueError('cross-repository payload')
                return freeze(json.loads(row['payload']))
            row=self._db.execute('SELECT repo_id,body FROM evidence WHERE evidence_id=?',(payload_ref,)).fetchone()
            if row and row['repo_id']==repo_id: return freeze({'evidence':json.loads(row['body'])})
            raise ValueError('unresolved payload reference')
    def _append_event(self,request,ctx):
        p=request.payload
        seq=self._db.execute('INSERT INTO events(repo_id,body) VALUES(?,?)',(ctx.repo_id,'{}')).lastrowid
        event=Event(event_id=uuid.uuid4().hex,seq=seq,event_type=p.event_type if isinstance(p,AppendObservation) else request.action,
                    occurred_at=p.occurred_at if isinstance(p,AppendObservation) else None,observed_at=time.time(),
                    task_id=getattr(p,'task_id',None),attempt_id=getattr(p,'attempt_id',None),
                    controller_epoch=ctx.controller_epoch,op_id=getattr(p,'op_id',None),
                    incident_id=getattr(p,'incident_id',None),payload_ref=getattr(p,'payload_ref',None) or request.request_id)
        self._db.execute('UPDATE events SET body=? WHERE seq=?',(_json(event),seq))
    def _scope(self,request,ctx):
        """Authorize against current objects/grants before replay lookup as well as writes."""
        p=request.payload; action=request.action
        task_id=attempt_id=op_id=None
        if isinstance(p,RegisterTask):
            if p.task.repo_id!=ctx.repo_id: raise PermissionError('cross-repository task')
            task_id=p.task.task_id
        elif isinstance(p,ClaimTask): task_id=p.task_id
        elif isinstance(p,Transition):
            if p.entity_kind=='task': task_id=p.entity_id
            elif p.entity_kind=='attempt':
                a=self._get('attempts','attempt_id',p.entity_id,Attempt,ctx.repo_id)
                task_id,attempt_id=a.task_id,a.attempt_id
                if ctx.role in ('WORKER','EXECUTOR') and a.runner_ref!=ctx.principal_ref: raise PermissionError('attempt runner mismatch')
            else: raise PermissionError('unknown transition entity')
            if ctx.role in ('WORKER','EXECUTOR') and p.entity_kind!='attempt': raise PermissionError('worker cannot certify task state')
        elif isinstance(p,(ReserveResources,ReleaseResources)):
            try:
                a=self._get('attempts','attempt_id',p.owner_ref,Attempt,ctx.repo_id)
                task_id,attempt_id=a.task_id,a.attempt_id
            except Rejection as exc:
                if exc.status=='denied': raise
                self._get('operations','op_id',p.owner_ref,Operation,ctx.repo_id)
                op_id=p.owner_ref
        elif isinstance(p,AcceptOperation): op_id=p.operation.op_id
        elif isinstance(p,SettleOperation): op_id=p.op_id
        elif isinstance(p,RecordEvidence):
            if p.evidence.producer!=ctx.principal_ref: raise PermissionError('evidence producer must match bound principal')
        elif isinstance(p,AppendObservation):
            task_id,attempt_id,op_id=p.task_id,p.attempt_id,p.op_id
            if p.attempt_id is not None:
                a=self._get('attempts','attempt_id',p.attempt_id,Attempt,ctx.repo_id)
                if p.task_id is not None and p.task_id!=a.task_id: raise PermissionError('observation task mismatch')
                task_id=a.task_id
            if p.op_id is not None: self._get('operations','op_id',p.op_id,Operation,ctx.repo_id)
        self.authority.check_scope(ctx,action,task_id=task_id,attempt_id=attempt_id,op_id=op_id)
        if isinstance(p,RegisterTask): self.authority.check_resources(ctx,action,self._claims_for_task(p.task,1))
        elif isinstance(p,ClaimTask): self.authority.check_resources(ctx,action,self._claims_for_task(self._task(p.task_id,ctx.repo_id).spec,1))
        elif isinstance(p,ReserveResources): self.authority.check_resources(ctx,action,p.claims)
        if isinstance(p,AcceptOperation):
            g=self.authority.grant(p.operation.grant_ref,ctx.principal_ref,ctx.repo_id,action)
            if op_id not in g.operation_ids or p.operation.target_ref not in g.resource_ids:
                raise PermissionError('effect outside host operation grant')
    def dispatch(self,request: ControlRequest,ctx: HostContext) -> ControlResult:
        if not isinstance(request,ControlRequest) or not isinstance(ctx,HostContext): raise ValueError('typed request and issued context required')
        with self._lock, self.authority._lock:
            self._alive(); meta=self._meta(); revision=meta['revision']
            def result(status,reason,data=None): return ControlResult(status=status,revision=revision,data=data or {},reason=reason)
            denied=self.authority.authorize(request,ctx,meta['controller_epoch'],meta['controller_principal'])
            if denied: return result(*denied)
            if ctx.repo_id not in self.authority.repos: return result('denied','unbound repository')
            if isinstance(request.payload,ActivateSuccessor): return result('denied','successor activation requires host API')
            if ctx.role=='C0':
                checked=self.check_controller_lease(ctx.repo_id,ctx.principal_ref,ctx.controller_epoch)
                if checked.status!='ok': return checked
                if meta['new_writes_stopped']: return result('blocked','controller new writes stopped for this epoch')
                if meta['controller_state']!='ACTIVE' and not isinstance(request.payload,PrepareHandoff):
                    return result('blocked','controller is draining')
            try:
                self._scope(request,ctx)
                grant_fingerprint=self.authority.grants.get(ctx.grant_ref)
                op_grant=self.authority.grants.get(request.payload.operation.grant_ref) if isinstance(request.payload,AcceptOperation) else None
                binding=hashlib.sha256(_json({'context':ctx,'request':request,'grant':grant_fingerprint,'op_grant':op_grant}).encode()).hexdigest()
            except (PermissionError,ValueError) as exc: return result('denied',str(exc))
            except Rejection as exc: return result(exc.status,exc.reason)
            prior=self._db.execute('SELECT binding,body FROM requests WHERE request_id=?',(request.request_id,)).fetchone()
            if prior:
                if prior['binding']!=binding: return result('denied','request ID belongs to different payload or host binding')
                return from_wire(ControlResult,json.loads(prior['body']))
            if request.expected_revision!=revision: return result('stale','state revision changed')
            try:
                self._db.execute('BEGIN IMMEDIATE')
                data,evidence_refs=self._apply(request,ctx,meta)
                self._append_event(request,ctx)
                self._db.execute('UPDATE metadata SET revision=revision+1 WHERE singleton=1')
                reply=ControlResult(status='ok',revision=revision+1,data=freeze(to_wire(data)),evidence_refs=evidence_refs)
                self._db.execute('INSERT INTO requests VALUES(?,?,?,?,?)',(request.request_id,binding,_json(reply),ctx.repo_id,_json({'action':request.action,'payload':request.payload})))
                self._db.execute('COMMIT')
                if isinstance(request.payload,ActivateSuccessor):
                    m=self._meta(); self.authority.activate(m['controller_principal'],m['controller_epoch'])
                return reply
            except Exception as exc:
                if self._db.in_transaction: self._db.execute('ROLLBACK')
                if isinstance(exc,Rejection): return result(exc.status,exc.reason)
                if isinstance(exc,(PermissionError,ValueError)): return result('denied',str(exc))
                if isinstance(exc,sqlite3.DatabaseError): return result('failed','state transaction failed; no mutation committed')
                raise
    def _validate_task(self,spec):
        for p in spec.read_set+spec.write_set: self.authority.canonical_path(spec.repo_id,p)
        for c in spec.resource_claims: self.authority.resource(spec.repo_id,c)
        if spec.task_id in spec.dependencies: raise ValueError('self-dependency')
        for dep in spec.dependencies:
            row=self._db.execute('SELECT repo_id FROM tasks WHERE task_id=?',(dep,)).fetchone()
            if row is not None and row['repo_id']!=spec.repo_id: raise ValueError('cross-repository dependency')
    def _attempt(self,identity,repo): return self._get('attempts','attempt_id',identity,Attempt,repo)
    def _operation(self,identity,repo): return self._get('operations','op_id',identity,Operation,repo)
    def _task(self,identity,repo): return self._get('tasks','task_id',identity,TaskRecord,repo)
    def _reserve(self,repo,owner,claims):
        expanded=[]
        for c in claims:
            canonical=self.authority.resource(repo,c)
            expanded.append(canonical)
            if c.resource_id.startswith('path:') and c.resource_id!=canonical.resource_id:
                expanded.append(c)  # Preserve alias spelling so later symlink retargeting cannot bypass claims.
        claims=tuple(expanded)
        # Compare canonical aliases AND current re-resolutions of previous path reservations.
        rows=[from_wire(ClaimRecord,json.loads(r['body'])) for r in self._db.execute('SELECT body FROM claims')]
        for candidate in claims:
            for old in rows:
                if old.owner_ref==owner: continue
                c=old.claim
                if candidate.resource_id.startswith('path:') and c.resource_id.startswith('path:'):
                    conflict=old.repo_id==repo and candidate.scope==c.scope and self._prefix(candidate.resource_id[5:],c.resource_id[5:])
                    if old.repo_id==repo:
                        actual=self.authority.canonical_path(repo,c.resource_id[5:])
                        conflict=conflict or self._prefix(candidate.resource_id[5:],actual)
                else:
                    # A host scope is an effect exclusivity domain, even across repository bindings.
                    conflict=candidate.scope==c.scope and not candidate.resource_id.startswith('path:') and not c.resource_id.startswith('path:')
                if conflict and 'exclusive' in (candidate.mode,c.mode): raise Rejection('blocked','resource conflict')
        for c in claims:
            existing=self._db.execute('SELECT body FROM claims WHERE owner_ref=? AND resource_id=? AND scope=?',(owner,c.resource_id,c.scope)).fetchone()
            if existing:
                old=from_wire(ClaimRecord,json.loads(existing['body']))
                if old.claim.generation!=c.generation: raise Rejection('denied','resource generation changed')
                if old.claim.mode=='exclusive': c=replace(c,mode='exclusive')
            value=ClaimRecord(repo_id=repo,owner_ref=owner,claim=c)
            self._db.execute('INSERT INTO claims VALUES(?,?,?,?,?) ON CONFLICT(owner_ref,resource_id,scope) DO UPDATE SET body=excluded.body',
                             (repo,owner,c.resource_id,c.scope,_json(value)))
    @staticmethod
    def _prefix(a,b): return a==b or a=='.' or b=='.' or a.startswith(b.rstrip('/')+'/') or b.startswith(a.rstrip('/')+'/')
    def _claims_for_task(self,spec,generation):
        # Store both declared and canonical names, protecting alias changes under cooperative control.
        claims=list(spec.resource_claims)
        for mode,paths in (('shared',spec.read_set),('exclusive',spec.write_set)):
            for path in paths:
                canonical=self.authority.canonical_path(spec.repo_id,path)
                claims.append(ResourceClaim(resource_id='path:'+path,mode=mode,scope=spec.repo_id,generation=generation))
        return tuple(claims)
    def _termination(self,owner,refs):
        receipt=self.authority.exit_receipt(owner)
        if receipt and receipt in refs:
            self._db.execute('INSERT OR REPLACE INTO termination_receipts VALUES(?,?)',(owner,receipt))
        return self._db.execute('SELECT receipt_ref FROM termination_receipts WHERE owner_ref=?',(owner,)).fetchone()
    def _acceptance(self,task,refs):
        if not task.spec.acceptance_refs or not refs: raise Rejection('blocked','host evidence gates required')
        evidence=[self._get('evidence','evidence_id',eid,EvidenceRecord,task.spec.repo_id) for eid in refs]
        aid=task.current_attempt_id
        runner=self._attempt(aid,task.spec.repo_id).runner_ref if aid else None
        now=time.time()
        for ref in task.spec.acceptance_refs:
            gate=self.authority.gates.get(ref)
            if gate is None: raise Rejection('blocked','acceptance gate not host-bound')
            if gate.candidate_sha!=task.spec.base_sha: raise Rejection('blocked','gate candidate does not match task baseline')
            match=False
            for e in evidence:
                required=('candidate_sha','target_sha','environment_ref','dependency_digest','fixture_digest','assertion_digest','command_ref')
                if (e.producer in gate.trusted_producers and e.producer!=runner and e.outcome=='PASS' and e.output_refs
                    and e.observed_at<=now and e.valid_until is not None and e.valid_until>now
                    and e.valid_until>=e.observed_at and all(getattr(e,k)==getattr(gate,k) for k in required)):
                    match=True; break
            if not match: raise Rejection('blocked','missing exact, fresh independent acceptance evidence')
    def _apply(self,request,ctx,meta):
        p=request.payload; repo=ctx.repo_id
        if isinstance(p,RegisterTask):
            self._validate_task(p.task)
            if self._db.execute('SELECT 1 FROM tasks WHERE task_id=?',(p.task.task_id,)).fetchone(): raise Rejection('denied','task ID already registered')
            self._put('tasks','task_id',p.task.task_id,repo,TaskRecord(spec=p.task,state='PLANNED'))
            return {'task_id':p.task.task_id},()
        if isinstance(p,ClaimTask):
            if meta['controller_state']!='ACTIVE': raise Rejection('blocked','controller is draining')
            t=self._task(p.task_id,repo)
            if t.state!='READY': raise Rejection('blocked','task not ready or already claimed')
            for dep in t.spec.dependencies:
                dependency=self._task(dep,repo)
                if dependency.state!='ACCEPTED': raise Rejection('blocked','dependency not accepted')
            for dep,version in t.spec.dependency_versions:
                dependency=self._task(dep,repo)
                if dependency.state!='ACCEPTED' or dependency.spec.base_sha!=version: raise Rejection('blocked','dependency version not accepted')
            runner=self.authority.principals.get(p.runner_ref)
            if runner is None or runner.repo_id!=repo or runner.role not in ('WORKER','EXECUTOR'):
                raise Rejection('denied','runner not host-bound to repository')
            # Admission and reservations share this transaction. I0's one slot is
            # independent of ordinary capacity; all other lane labels count as ordinary.
            integration=t.spec.lane=='integration'
            active=0
            for a in self.snapshot(repo).attempts:
                owns_claims=self._db.execute('SELECT 1 FROM claims WHERE owner_ref=?',(a.attempt_id,)).fetchone() is not None
                inflight=a.state not in ('EXITED','FAILED','CANCELLED','SUPERSEDED') or owns_claims
                if inflight and (self._task(a.task_id,repo).spec.lane=='integration')==integration:
                    active+=1
            limit=meta['integration_slots'] if integration else meta['capacity']
            if active>=limit: raise Rejection('blocked','integration capacity reached' if integration else 'ordinary worker capacity reached')
            if t.spec.auth_refs:
                for ref in t.spec.auth_refs:
                    self.authority.grant(ref,ctx.principal_ref,repo,'claim')
            generation=max((a.generation for a in self.snapshot(repo).attempts if a.task_id==p.task_id),default=0)+1
            aid='attempt-'+uuid.uuid4().hex
            self._reserve(repo,aid,self._claims_for_task(t.spec,generation))
            a=Attempt(attempt_id=aid,task_id=p.task_id,generation=generation,state='RESERVED',runner_ref=p.runner_ref)
            self._put('attempts','attempt_id',aid,repo,a)
            self._put('tasks','task_id',p.task_id,repo,replace(t,state='RUNNING',current_attempt_id=aid))
            return {'attempt_id':aid,'attempt':a},()
        if isinstance(p,Transition):
            if p.entity_kind=='task':
                t=self._task(p.entity_id,repo)
                allowed={'PLANNED':{'READY','BLOCKED','CANCEL_REQUESTED'},'READY':{'BLOCKED','CANCEL_REQUESTED'},
                         'RUNNING':{'REVIEW_READY','BLOCKED','CANCEL_REQUESTED'},'REVIEW_READY':{'INTEGRATION_READY','BLOCKED','CANCEL_REQUESTED'},
                         'INTEGRATION_READY':{'ACCEPTED','BLOCKED','CANCEL_REQUESTED'},'BLOCKED':{'READY','CANCEL_REQUESTED'},'CANCEL_REQUESTED':{'CANCELLED'}}
                if p.state not in allowed.get(t.state,set()): raise Rejection('denied','invalid task state transition')
                if p.state=='READY' and t.current_attempt_id:
                    old=self._attempt(t.current_attempt_id,repo)
                    if old.state not in ('EXITED','FAILED','CANCELLED','SUPERSEDED') or self._db.execute('SELECT 1 FROM claims WHERE owner_ref=?',(old.attempt_id,)).fetchone():
                        raise Rejection('blocked','previous attempt still owns resources or is uncertain')
                if p.state in ('REVIEW_READY','INTEGRATION_READY','ACCEPTED'):
                    if not t.current_attempt_id or self._attempt(t.current_attempt_id,repo).state!='EXITED': raise Rejection('denied','worker still running or unknown')
                    # Also protect persisted terminal states written by older versions.
                    if not self._termination(t.current_attempt_id,()): raise Rejection('blocked','verified host executor termination required')
                if p.state=='CANCELLED' and t.current_attempt_id:
                    a=self._attempt(t.current_attempt_id,repo)
                    if a.state!='CANCELLED' or not self._termination(a.attempt_id,()): raise Rejection('blocked','executor cancellation not confirmed')
                if p.state=='ACCEPTED': self._acceptance(t,p.evidence_refs)
                if p.state=='CANCEL_REQUESTED' and t.current_attempt_id:
                    a=self._attempt(t.current_attempt_id,repo)
                    if a.state not in ('EXITED','FAILED','CANCELLED','SUPERSEDED'):
                        self._put('attempts','attempt_id',a.attempt_id,repo,replace(a,state='CANCEL_REQUESTED'))
                self._put('tasks','task_id',p.entity_id,repo,replace(t,state=p.state))
                return {'task_id':p.entity_id,'state':p.state},p.evidence_refs
            a=self._attempt(p.entity_id,repo); t=self._task(a.task_id,repo)
            if t.current_attempt_id!=a.attempt_id or a.state=='SUPERSEDED': raise Rejection('stale','attempt superseded')
            allowed={'RESERVED':{'STARTING','CANCEL_REQUESTED','FAILED'},'STARTING':{'RUNNING','EXITED','FAILED','UNKNOWN','CANCEL_REQUESTED'},
                     'RUNNING':{'EXITED','FAILED','UNKNOWN','CANCEL_REQUESTED'},'CANCEL_REQUESTED':{'CANCELLED','EXITED','FAILED','UNKNOWN'},
                     'UNKNOWN':{'RUNNING','EXITED','FAILED','CANCELLED'},'EXITED':{'EXITED'},'FAILED':{'FAILED'},'CANCELLED':{'CANCELLED'}}
            if p.state not in allowed.get(a.state,set()): raise Rejection('denied','invalid attempt state transition')
            if p.state in ('EXITED','FAILED','CANCELLED'):
                if not self._termination(a.attempt_id,p.result_refs): raise Rejection('denied','verified host executor termination required')
            if p.process_ref and p.process_ref.runner_ref!=a.runner_ref: raise Rejection('denied','process runner mismatch')
            if a.process_ref and p.process_ref and a.process_ref!=p.process_ref: raise Rejection('denied','process identity changed')
            a=replace(a,state=p.state,result_refs=p.result_refs or a.result_refs,process_ref=p.process_ref or a.process_ref)
            self._put('attempts','attempt_id',a.attempt_id,repo,a)
            return {'attempt_id':a.attempt_id,'state':a.state},()
        if isinstance(p,ReserveResources):
            try:
                a=self._attempt(p.owner_ref,repo)
                if a.state not in ('RESERVED','STARTING','RUNNING'): raise Rejection('blocked','attempt cannot acquire new resources')
                spec=self._task(a.task_id,repo).spec
                permitted=self._claims_for_task(spec,a.generation)
                for c in p.claims:
                    canonical=self.authority.resource(repo,c)
                    if not any(canonical==r for r in permitted): raise Rejection('denied','undeclared task resource')
            except Rejection as exc:
                if exc.reason!='unknown entity': raise
                raise Rejection('denied','operations reserve targets only at accept_operation')
            self._reserve(repo,p.owner_ref,p.claims)
            return {'owner_ref':p.owner_ref},()
        if isinstance(p,ReleaseResources):
            try:
                owner=self._attempt(p.owner_ref,repo)
                terminal=owner.state in ('EXITED','FAILED','CANCELLED','SUPERSEDED')
            except Rejection as exc:
                if exc.status=='denied': raise
                owner=self._operation(p.owner_ref,repo); terminal=owner.state in ('SUCCEEDED','FAILED')
            if not terminal: raise Rejection('blocked','running, cancelled-but-running or unknown owner retains claims')
            if not self._termination(p.owner_ref,()): raise Rejection('denied','verified executor stop/readback required')
            self._db.execute('DELETE FROM claims WHERE owner_ref=? AND repo_id=?',(p.owner_ref,repo))
            return {'owner_ref':p.owner_ref},()
        if isinstance(p,AcceptOperation):
            op=p.operation
            old=self._db.execute('SELECT repo_id,body FROM operations WHERE op_id=?',(op.op_id,)).fetchone()
            if old:
                prior=self._operation(op.op_id,repo)
                identity=('kind','target_ref','payload_digest','expected_target_version','grant_ref','executor_ref')
                if any(getattr(op,k)!=getattr(prior,k) for k in identity): raise Rejection('denied','operation ID binding changed')
                return {'op_id':op.op_id,'operation':prior,'replayed':True},()
            if meta['controller_state']!='ACTIVE': raise Rejection('blocked','controller is draining')
            if op.state!='PREPARED': raise Rejection('denied','new operation must be prepared')
            if self._db.execute('SELECT 1 FROM attempts WHERE attempt_id=?',(op.op_id,)).fetchone(): raise Rejection('denied','owner ID collision')
            host=next((r for r in self.authority.repos[repo].resources if r.resource_id==op.target_ref),None)
            if host is None: raise Rejection('denied','effect target not host-bound')
            if op.executor_ref is not None:
                executor=self.authority.principals.get(op.executor_ref)
                if executor is None or executor.repo_id!=repo or executor.role not in ('EXECUTOR','WORKER'): raise Rejection('denied','executor not host-bound')
            claims=(replace(host,mode='exclusive'),)+p.claims
            grant=self.authority.grant(op.grant_ref,ctx.principal_ref,repo,'accept_operation')
            if any(c.resource_id not in grant.resource_ids for c in claims): raise Rejection('denied','additional effect resource outside grant')
            self._reserve(repo,op.op_id,claims)
            op=replace(op,state='ACCEPTED')
            self._put('operations','op_id',op.op_id,repo,op)
            return {'op_id':op.op_id,'operation':op},()
        if isinstance(p,SettleOperation):
            op=self._operation(p.op_id,repo)
            allowed={'ACCEPTED':{'RUNNING','SUCCEEDED','FAILED','UNKNOWN'},'RUNNING':{'SUCCEEDED','FAILED','UNKNOWN'},'UNKNOWN':{'SUCCEEDED','FAILED'},'SUCCEEDED':{'SUCCEEDED'},'FAILED':{'FAILED'}}
            if p.state not in allowed.get(op.state,set()): raise Rejection('denied','invalid operation transition')
            if p.state in ('SUCCEEDED','FAILED'):
                if ctx.principal_ref!=op.executor_ref or not self._termination(op.op_id,p.result_refs): raise Rejection('denied','bound executor and host readback required')
            op=replace(op,state=p.state,result_refs=p.result_refs or op.result_refs)
            self._put('operations','op_id',op.op_id,repo,op)
            return {'op_id':op.op_id,'operation':op},()
        if isinstance(p,RecordEvidence):
            e=p.evidence
            existing=self._db.execute('SELECT 1 FROM evidence WHERE evidence_id=?',(e.evidence_id,)).fetchone()
            if existing:
                if self._get('evidence','evidence_id',e.evidence_id,EvidenceRecord,repo)!=e: raise Rejection('denied','immutable evidence ID changed')
            else: self._put('evidence','evidence_id',e.evidence_id,repo,e)
            return {'evidence_id':e.evidence_id},(e.evidence_id,)
        if isinstance(p,AppendObservation):
            return {'recorded':True},()
        if isinstance(p,PrepareHandoff):
            return {'checkpoint':self._prepare_checkpoint(repo,p.checkpoint_id,p.new_principal,meta)},()
        if isinstance(p,ActivateSuccessor):
            raise Rejection('denied','successor activation requires host API')
        if isinstance(p,SetCapacity):
            if not 1<=p.workers<=6 or p.integration_slots!=1: raise Rejection('denied','capacity outside fixed policy')
            self._db.execute('UPDATE metadata SET capacity=?,integration_slots=? WHERE singleton=1',(p.workers,p.integration_slots))
            return {'capacity':p.workers,'integration_slots':p.integration_slots},()
        raise Rejection('denied','unknown named action')
