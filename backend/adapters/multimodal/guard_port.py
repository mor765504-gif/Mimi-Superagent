"""Private FD guard port. A trusted host must register native-approved bindings.

Registration is not a grant. Broker/Core must check actual current native,
read, processing and enterprise permissions through its own transaction.
"""
import array
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
import socket
import stat
import struct
import threading
import time
import uuid
import wave

NFD=11  # four locks; head/jobs/materials/source/artifact; control+data directory


class GuardDenied(Exception): pass


def _digest(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def _identity(fd):
    s=os.fstat(fd)
    return (s.st_dev,s.st_ino,s.st_uid,stat.S_IMODE(s.st_mode))


def _bytes(fd,limit):
    s=os.fstat(fd)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size>limit:
        raise GuardDenied('invalid_or_unlinked_file')
    os.lseek(fd,0,os.SEEK_SET);parts=[];total=0
    while True:
        b=os.read(fd,65536)
        if not b:break
        total+=len(b)
        if total>limit:raise GuardDenied('file_too_large')
        parts.append(b)
    if os.fstat(fd).st_nlink!=1:raise GuardDenied('stale_file')
    return b''.join(parts)


def _hash(fd,limit):
    s=os.fstat(fd)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size>limit:
        raise GuardDenied('invalid_or_unlinked_file')
    os.lseek(fd,0,os.SEEK_SET);h=hashlib.sha256();total=0
    while True:
        block=os.read(fd,65536)
        if not block:break
        total+=len(block)
        if total>limit:raise GuardDenied('file_too_large')
        h.update(block)
    if os.fstat(fd).st_nlink!=1:raise GuardDenied('stale_file')
    return h.hexdigest(),total


@dataclass(frozen=True)
class Registration:
    identities: tuple
    school_uid: int
    store_id: str
    epoch: str
    operation_id: str
    task_ref: str
    attempt: str
    target: str
    original_json: str
    source_name: str
    artifact_name: str


class HostRegistry:
    """In-process, one-shot capability table. No registration over the wire."""
    def __init__(self,*,clock=time.monotonic,ttl=60,limit=128):
        if not callable(clock) or type(ttl) not in (int,float) or not 0<ttl<=300 or type(limit) is not int or not 0<limit<=128:
            raise GuardDenied('invalid_registry_bounds')
        self._lock=threading.Lock();self._items={};self._clock=clock;self._ttl=ttl;self._limit=limit
    def register(self,registration):
        if type(registration) is not Registration:raise GuardDenied('host_registration_required')
        token=uuid.uuid4().hex
        with self._lock:
            now=self._clock()
            self._items={k:v for k,v in self._items.items() if v[0]>now}
            if len(self._items)>=self._limit:raise GuardDenied('registry_full')
            self._items[token]=(now+self._ttl,registration)
        return token
    def take(self,token):
        with self._lock:
            result=self._items.pop(token,None)
            if result is None or result[0]<=self._clock():raise GuardDenied('unknown_expired_or_reused_capability')
        return result[1]


def export_locked(guard,store,registry,ref,*,task_ref,target,school_uid):
    """Called only by native-authorized School host inside operation+publication+writer.

    Host owns registration issuance and must independently resolve approved
    target and current source; no model/client supplies this binding.
    """
    op=guard._current()
    if op is None or school_uid!=os.geteuid() or not target or not task_ref:raise GuardDenied('host_binding_required')
    # MM JobStore.load enters an existing write transaction and replaces
    # jobs.json even on read; use its checked read-only state under writer lock.
    from adapters.capability_contracts import ProviderJob
    from adapters.multimodal.production import read_json
    stored=read_json(guard.root/'jobs.json')[op.attempt_id]
    job,meta=ProviderJob.from_dict(stored[0]),stored[1]
    if (job.task_ref!=task_ref or job.attempt_id!=op.attempt_id or job.state!='succeeded' or
            meta.get('phase')!='archived' or meta.get('material_ref')!=ref.to_dict() or
            len(job.artifact_refs)!=1 or 'input_coverage' not in meta):raise GuardDenied('archive_required')
    artifact_name=job.artifact_refs[0].removeprefix('blob:')
    if artifact_name!='result-'+hashlib.sha256(op.attempt_id.encode()).hexdigest()+'.json':
        raise GuardDenied('artifact_mismatch')
    source_name=registry.row(ref)['filename']
    fds=list(guard.duplicate_guard_bundle())
    try:
        for path in (guard.control.path,guard.root/'jobs.json',guard.root/'materials.json',
                     guard.root/source_name,guard.root/artifact_name):
            fds.append(os.open(path,os.O_RDONLY|os.O_NOFOLLOW))
        for path in (guard.control_root,guard.root):
            fds.append(os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW))
        reg=Registration(tuple(_identity(x) for x in fds),school_uid,op.store_id,op.store_epoch,
                         op.operation_id,task_ref,op.attempt_id,target,
                         json.dumps(ref.to_dict(),sort_keys=True,separators=(',',':'),ensure_ascii=False),
                         source_name,artifact_name)
        return tuple(fds),reg
    except BaseException:
        for fd in fds:os.close(fd)
        raise


def send(sock,token,fds):
    if len(fds)!=NFD:raise GuardDenied('fd_count')
    encoded=token.encode('ascii')
    if len(encoded)!=32:raise GuardDenied('token_invalid')
    if sock.sendmsg([encoded],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',fds))])!=32:
        raise GuardDenied('short_send')


@contextmanager
def receive(sock, registry, *, configured_school_uid):
    from adapters.secretary_school.broker import peer_uid
    fds=[];life=threading.RLock();active=[False]
    try:
        wire,anc,flags,_=sock.recvmsg(32,socket.CMSG_SPACE(NFD*4+64),getattr(socket,'MSG_CMSG_CLOEXEC',0))
        bad=False
        for level,kind,data in anc:
            if level!=socket.SOL_SOCKET or kind!=socket.SCM_RIGHTS:bad=True;continue
            values=array.array('i');values.frombytes(data[:len(data)-len(data)%values.itemsize]);fds.extend(values)
        for fd in fds:os.set_inheritable(fd,False)
        if bad or flags&(socket.MSG_CTRUNC|socket.MSG_TRUNC) or len(fds)!=NFD:raise GuardDenied('bad_ancillary')
        if peer_uid(sock)!=configured_school_uid:raise GuardDenied('peer_denied')
        while len(wire)<32:
            more=sock.recv(32-len(wire))
            if not more:raise GuardDenied('short_token')
            wire+=more
        token=wire.decode('ascii')
        reg=registry.take(token)
        if reg.school_uid!=configured_school_uid or tuple(_identity(x) for x in fds)!=reg.identities:
            raise GuardDenied('fd_identity_mismatch')
        if (type(reg.school_uid) is not int or reg.school_uid<=0 or
            len({(x[0],x[1]) for x in reg.identities})!=NFD or
            any(x[2]!=reg.school_uid or x[3]!=0o600 for x in reg.identities[:9]) or
            any(x[2]!=reg.school_uid or x[3]!=0o700 for x in reg.identities[9:])):
            raise GuardDenied('fd_ownership_or_alias')
        if any(fcntl.fcntl(fd,fcntl.F_GETFL)&os.O_ACCMODE != os.O_RDONLY for fd in fds[4:]):
            raise GuardDenied('data_fd_not_readonly')
        # Never LOCK_UN, even on rejection: closing our copies preserves any
        # sender copies, and releases kernel locks only at the last close.
        for fd,mode in zip(fds[:4],(fcntl.LOCK_SH,fcntl.LOCK_EX,fcntl.LOCK_EX,fcntl.LOCK_EX)):
            try:fcntl.flock(fd,mode|fcntl.LOCK_NB)
            except BlockingIOError:raise GuardDenied('guard_busy') from None
        active[0]=True
        def check():
            with life:
                if not active[0]:raise GuardDenied('capability_closed')
                return _validate(reg,fds)
        view=check()
        yield view,check
    finally:
        with life:
            active[0]=False
            for fd in fds:
                try:os.close(fd)
                except OSError:pass


def _validate(reg,fds):
    if tuple(_identity(x) for x in fds)!=reg.identities:raise GuardDenied('fd_changed')
    try:
        if not all(stat.S_ISDIR(os.fstat(fd).st_mode) for fd in fds[9:]):
            raise GuardDenied('directory_fd_required')
        attempt_name='attempt-'+hashlib.sha256(reg.attempt.encode()).hexdigest()+'.lock'
        names=('lifecycle.lock','lease-'+reg.operation_id+'.lock',attempt_name,'writers.lock',
               'mm-control.json','jobs.json','materials.json',reg.source_name,reg.artifact_name)
        # Directory lookup uses the receiver's real OS authority. A different
        # unprivileged UID without search permission is denied, never bypassed.
        for index,name in enumerate(names):
            directory=fds[9] if index in (0,1,2,3,4) else fds[10]
            current=os.stat(name,dir_fd=directory,follow_symlinks=False)
            if not stat.S_ISREG(current.st_mode) or (current.st_dev,current.st_ino)!=(reg.identities[index][0],reg.identities[index][1]):
                raise GuardDenied('current_path_identity_mismatch')
        head=json.loads(_bytes(fds[4],8*1024*1024));jobs_raw=_bytes(fds[5],32*1024*1024)
        materials_raw=_bytes(fds[6],32*1024*1024)
        jobs=json.loads(jobs_raw);materials=json.loads(materials_raw)
        original=json.loads(reg.original_json)
        job,meta=jobs[reg.attempt]
        relation=meta['input_coverage']
        source_hash,source_size=_hash(fds[7],100*1024*1024)
        artifact_bytes=_bytes(fds[8],8*1024*1024);artifact=json.loads(artifact_bytes)
        observed=dict(sha256=hashlib.sha256(jobs_raw).hexdigest(),size=len(jobs_raw))
        source_record=materials[original['blob_ref']]
        if (head['state']!='READY' or head['store_id']!=reg.store_id or head['store_epoch']!=reg.epoch or
            head['leases'][reg.operation_id]['epoch']!=reg.epoch or head['leases'][reg.operation_id]['publication'] is not True or
            head['leases'][reg.operation_id]['kind'] not in ('start','resume') or
            head['attempts'][reg.attempt]['claimed'] is not True or head['current_files']['jobs.json']!=observed or
            head['current_files']['materials.json']!=dict(sha256=hashlib.sha256(materials_raw).hexdigest(),size=len(materials_raw)) or
            head['current_files'][reg.source_name]!=dict(sha256=source_hash,size=source_size) or
            head['current_files'][reg.artifact_name]!=dict(sha256=hashlib.sha256(artifact_bytes).hexdigest(),size=len(artifact_bytes)) or
            source_record['filename']!=reg.source_name or source_record['material']!=original or source_hash!=original['sha256'] or
            job['attempt_id']!=reg.attempt or job['task_ref']!=reg.task_ref or job['state']!='succeeded' or
            job['provider']!='bailian' or
            job['artifact_refs']!=['blob:'+reg.artifact_name] or meta['material_ref']!=original or meta['phase']!='archived' or
            meta.get('source_material_ref') is not None or meta.get('gaps') or meta['result']!=artifact or
            not isinstance(relation,dict)):
            raise GuardDenied('binding_mismatch')
        version=relation.get('version')
        if version=='filetrans-input/1':
            obs=meta['filetrans_input']
            if (job['model']!='qwen3-asr-flash-filetrans' or not job['provider_job_id'] or
                relation!=dict(obs,completion_sha256=_digest(artifact)) or
            set(obs)!={'version','store_id','attempt','task_ref','original','provider_binding_sha256','provider_job_id','input','parts'} or
                obs['provider_job_id']!=job['provider_job_id']):raise GuardDenied('binding_mismatch')
            frame_key='frame_count'
        elif version=='host-wav-coverage/1':
            obs={k:v for k,v in relation.items() if k!='completion_sha256'}
            if (job['model']!='qwen3-asr-flash' or job['provider_job_id'] is not None or
                set(obs)!={'version','store_id','attempt','task_ref','original','provider_binding_sha256','input','parts'} or
                relation.get('completion_sha256')!=_digest(artifact)):raise GuardDenied('binding_mismatch')
            frame_key='total_frames'
        else:raise GuardDenied('coverage_version_unsupported')
        if (original['kind']!='original' or original['mime']!='audio/wav' or
            obs['original']!=original or obs['attempt']!=reg.attempt or obs['task_ref']!=reg.task_ref or
            obs['store_id']!=reg.store_id or
            obs['provider_binding_sha256']!=meta['binding_fingerprint']):raise GuardDenied('binding_mismatch')
        inp=obs['input']; frames=inp[frame_key]; rate=inp['sample_rate']
        if (set(inp)!={'source_sha256',frame_key,'sample_rate','channels','sample_width'} or
                type(frames) is not int or frames<1 or type(rate) is not int or rate<1 or
                type(inp['channels']) is not int or inp['channels']<1 or
                type(inp['sample_width']) is not int or inp['sample_width'] not in (1,2,3,4) or
                inp['source_sha256']!=source_hash or obs['parts']!=[dict(start_frame=0,end_frame=frames,input_sha256=source_hash)]):
            raise GuardDenied('coverage_mismatch')
        with os.fdopen(os.dup(fds[7]),'rb') as f:
            f.seek(0)
            with wave.open(f,'rb') as w:
                if (w.getnframes(),w.getframerate(),w.getnchannels(),w.getsampwidth(),w.getcomptype()) != (frames,rate,inp['channels'],inp['sample_width'],'NONE'):
                    raise GuardDenied('duration_mismatch')
                remaining=frames
                while remaining:
                    take=min(remaining,max(1,65536//(inp['channels']*inp['sample_width'])))
                    if len(w.readframes(take))!=take*inp['channels']*inp['sample_width']:
                        raise GuardDenied('audio_truncated')
                    remaining-=take
        for fd in fds[4:9]:
            if os.fstat(fd).st_nlink!=1:raise GuardDenied('stale_file')
        return dict(store_id=reg.store_id,store_epoch=reg.epoch,attempt_id=reg.attempt,task_ref=reg.task_ref,target=reg.target,
                    original=original,archived_result=artifact,frame_count=frames,sample_rate=rate,provider_job_id=job['provider_job_id'],
                    job=job,metadata=meta,input_coverage=relation)
    except GuardDenied:raise
    except (KeyError,TypeError,ValueError,OSError,wave.Error) as exc:raise GuardDenied('invalid_current_view') from exc
