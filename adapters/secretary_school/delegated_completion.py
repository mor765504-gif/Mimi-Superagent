"""Host-only registration and FD completion channel for delegated ASR.

Guard implementation and Core adapter are installed by the host, never wire
input. MM producer, native approvals and final Core authorization remain owners.
"""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import select
import stat
import threading
import time


def _hex(value, length):
    return type(value) is str and re.fullmatch('[0-9a-f]{%d}' % length, value) is not None


def _file_info(path, uid, directory=False):
    info = os.stat(path, follow_symlinks=False)
    if ((not stat.S_ISDIR(info.st_mode) if directory else not stat.S_ISREG(info.st_mode)) or
            info.st_uid != uid or stat.S_IMODE(info.st_mode) != (0o700 if directory else 0o600) or
            (not directory and info.st_nlink != 1)):
        raise PermissionError('registered_mm_path_invalid')
    return (info.st_dev, info.st_ino, info.st_uid, stat.S_IMODE(info.st_mode))


def _json(path, uid, limit):
    _file_info(path, uid)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if info.st_size > limit or info.st_uid != uid or not stat.S_ISREG(info.st_mode):
            raise PermissionError('registered_mm_file_invalid')
        data = stream.read(limit + 1)
        if len(data) > limit: raise PermissionError('registered_mm_file_invalid')
        return json.loads(data)


class _ExpectedToken:
    def __init__(self, registry, token): self.registry, self.token = registry, token
    def take(self, token):
        if token != self.token: raise PermissionError('capability_token_mismatch')
        return self.registry.take(token)


class DelegatedCompletion:
    def __init__(self, *, school_uid, mm_root, mm_control_root, preparations, core, guard_api):
        if type(school_uid) is not int or school_uid <= 0 or not callable(getattr(core,'call_delegated',None)):
            raise ValueError('delegated_host_unconfigured')
        roots = [Path(mm_root), Path(mm_control_root)]
        if any(not p.is_absolute() or p.resolve() != p for p in roots) or roots[0] == roots[1]:
            raise ValueError('delegated_roots_invalid')
        self.data, self.control = roots
        self.school_uid, self.preparations, self.core, self.guard = school_uid, preparations, core, guard_api
        self.registry = guard_api.HostRegistry()
        self.pending = {}
        self.lock = threading.Lock()

    def _lookup(self, handle):
        if not _hex(handle,64): raise PermissionError('invalid_handle')
        return self.preparations.completion_lookup(handle)

    def _registration(self, handle, operation_id):
        if not _hex(operation_id,32): raise PermissionError('invalid_operation')
        # The preparation lookup verifies the held source and native admission.
        lookup = self._lookup(handle)
        prep, arguments = lookup['preparation'], lookup['arguments']
        proc, original, source_binding = prep['processing_binding'], prep['material'], prep['source_binding']
        target = arguments['options']['_transcript_target']
        if (prep.get('action','dispatch') not in ('dispatch','resume') or
                type(target) is not dict or set(target) != {'mode','transcript_id','expected_revision'} or
                target['mode'] not in ('new','existing') or type(target['transcript_id']) is not str or
                not target['transcript_id'] or type(target['expected_revision']) is not int or
                target['expected_revision'] < 0 or proc['material_ref'] != original or
                proc['operation'] != 'transcribe_audio' or arguments['material_ref'] != original or
                any(type(source_binding.get(k)) is not str or not source_binding[k] for k in ('owner','chat','profile','task')) or
                any(proc['principal'].get(k) != source_binding.get(k) for k in ('owner','chat','profile','task'))):
            raise PermissionError('native_target_mismatch')
        attempt = proc['attempt_id']; task = proc['principal']['task']
        if type(attempt) is not str or not attempt or type(task) is not str or not task:
            raise PermissionError('native_attempt_invalid')
        _file_info(self.data,self.school_uid,True); _file_info(self.control,self.school_uid,True)
        head = _json(self.control/'mm-control.json',self.school_uid,8*1024*1024)
        jobs = _json(self.data/'jobs.json',self.school_uid,32*1024*1024)
        materials = _json(self.data/'materials.json',self.school_uid,32*1024*1024)
        lease = head['leases'][operation_id]; epoch = head['store_epoch']
        if (head['state'] != 'READY' or lease['epoch'] != epoch or lease['publication'] is not True or
                lease['kind'] not in ('start','resume') or head['attempts'][attempt]['claimed'] is not True or
                proc['store_epoch'] != epoch):
            raise PermissionError('current_mm_lease_required')
        job,meta = jobs[attempt]
        archived_task = job['task_ref']
        if (job['attempt_id'] != attempt or not isinstance(archived_task,str) or not archived_task or
                (prep.get('action','dispatch') != 'resume' and archived_task != task) or
                job['state'] != 'succeeded' or
                meta['phase'] != 'archived' or meta['material_ref'] != original or
                meta.get('approved_transcript_target') != target):
            raise PermissionError('current_mm_archive_required')
        source_name=materials[original['blob_ref']]['filename']
        if materials[original['blob_ref']]['material'] != original:
            raise PermissionError('current_mm_original_required')
        artifact_name='result-'+hashlib.sha256(attempt.encode()).hexdigest()+'.json'
        if job['artifact_refs'] != ['blob:'+artifact_name] or not isinstance(source_name,str) or Path(source_name).name != source_name:
            raise PermissionError('current_mm_path_required')
        names=['lifecycle.lock','lease-'+operation_id+'.lock',
               'attempt-'+hashlib.sha256(attempt.encode()).hexdigest()+'.lock','writers.lock','mm-control.json']
        paths=[self.control/name for name in names] + [self.data/'jobs.json',self.data/'materials.json',
               self.data/source_name,self.data/artifact_name]
        identities=tuple(_file_info(path,self.school_uid) for path in paths) + (
            _file_info(self.control,self.school_uid,True),_file_info(self.data,self.school_uid,True))
        reg=self.guard.Registration(identities,self.school_uid,head['store_id'],epoch,operation_id,archived_task,attempt,
            target['transcript_id'],json.dumps(original,sort_keys=True,separators=(',',':'),ensure_ascii=False),source_name,artifact_name)
        return reg, target, lookup

    def register(self, *, peer, handle, operation_id):
        if peer != self.school_uid: raise PermissionError('school_peer_required')
        reg,target,lookup = self._registration(handle,operation_id)
        token=self.registry.register(reg)
        with self.lock:
            now=time.monotonic(); self.pending={k:v for k,v in self.pending.items() if v[0]>now}
            if len(self.pending)>=128: raise PermissionError('registration_full')
            self.pending[token]=(now+60,handle,operation_id,target,lookup)
        return {'token':token}

    def commit(self, connection, *, peer, handle, request, token):
        if peer != self.school_uid or not _hex(token,32) or not _hex(handle,64):
            raise PermissionError('school_capability_required')
        if (type(request) is not dict or set(request) != {'handle','transcript_id','expected_revision'} or
                request['handle'] != handle or type(request['transcript_id']) is not str or
                type(request['expected_revision']) is not int):
            raise PermissionError('native_target_mismatch')
        with self.lock:
            item=self.pending.pop(token,None)
        if item is None or time.monotonic() >= item[0] or item[1] != handle:
            raise PermissionError('capability_invalid')
        _,_,operation_id,target,old_lookup=item
        if request['transcript_id'] != target['transcript_id'] or request['expected_revision'] != target['expected_revision']:
            raise PermissionError('native_target_mismatch')
        # Re-resolve everything before acknowledging the descriptor phase.
        _,now_target,now_lookup=self._registration(handle,operation_id)
        if now_target != target or now_lookup != old_lookup: raise PermissionError('current_source_changed')
        connection.settimeout(max(.001, item[0]-time.monotonic()))
        connection.sendall(b'{"status":"ready"}\n')
        with self.guard.receive(connection,_ExpectedToken(self.registry,token),configured_school_uid=self.school_uid) as (view, guard_check):
            if self._lookup(handle) != old_lookup: raise PermissionError('current_source_changed')
            source_row=self.preparations.rows.get(handle)
            def current_lookup(requested):
                # Pure in-process check. Core rechecks policy and tickets itself.
                row=self.preparations.rows.get(requested)
                if (row is None or self.preparations.broker.verifier.clock() >= row['expires'] or
                        row is not source_row or requested != handle or time.monotonic() >= row['deadline'] or
                        select.select([row['connection']],[],[],0)[0]):
                    raise PermissionError('current_source_unavailable')
                value={'preparation':deepcopy(row['arguments']),'arguments':deepcopy(row['admitted_arguments'])}
                if value != old_lookup: raise PermissionError('current_source_changed')
                return value
            def check():
                current_lookup(handle)
                return guard_check()
            return self.core.call_delegated(request,view=view,check=check,completion_lookup=current_lookup)
