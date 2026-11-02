"""Host-only School->Broker delegated ASR completion client (port 336).

This module neither grants approval nor accepts untrusted roots or fds. Its
caller supplies the already-selected host store/registry/ref and live handle;
Broker independently resolves current native approval and target.
"""
import json
import os
from pathlib import Path
import re
import socket

from .guard_port import export_locked,send,GuardDenied

MAX_LINE=65536


class CompletionUnknown(Exception):
    """Commit request may have reached Broker; never automatically retry."""


def _line(sock):
    raw=bytearray()
    while len(raw)<=MAX_LINE:
        b=sock.recv(1)
        if not b:raise EOFError('broker_response_eof')
        if b==b'\n':
            value=json.loads(bytes(raw))
            if type(value) is not dict:raise ValueError('invalid_broker_response')
            return value
        raw.extend(b)
    raise ValueError('broker_response_too_large')


def _packet(tool,args):
    return json.dumps(dict(tool=tool,arguments=args,credential={}),separators=(',',':'),ensure_ascii=False).encode()+b'\n'


def _connect(path,timeout):
    if not isinstance(path,(str,Path)) or not Path(path).is_absolute():raise ValueError('absolute_broker_path_required')
    s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    try:s.settimeout(timeout);s.connect(str(path));return s
    except BaseException:s.close();raise


def complete(broker_path, *, store, registry, original, handle, transcript_id,
             expected_revision, task_ref, attempt_id, timeout=10):
    """Send one completion and wait for the transaction reply while holding MM.

    This is a host port; `handle` and target are not grants. Broker must resolve
    both against its held native source and its approved exact target.
    """
    if (os.geteuid()<=0 or not isinstance(handle,str) or not re.fullmatch(r'[0-9a-f]{64}',handle) or
        not isinstance(transcript_id,str) or not transcript_id or transcript_id!=transcript_id.strip() or
        type(expected_revision) is not int or expected_revision<0 or
        not isinstance(attempt_id,str) or not attempt_id or not isinstance(task_ref,str) or not task_ref or
        getattr(registry.state,'guard',None) is not store.guard):
        raise GuardDenied('invalid_host_binding')
    guard=store.guard
    if guard._current() is not None:raise GuardDenied('nested_mm_operation')
    request=dict(handle=handle,transcript_id=transcript_id,expected_revision=expected_revision)
    fds=();commit_sent=False
    try:
        with store.operation(attempt_id=attempt_id,kind='resume') as op:
            with guard.publication(op.store_epoch):
                with guard.writer():
                    fds,_=export_locked(guard,store,registry,original,task_ref=task_ref,
                                         target=transcript_id,school_uid=os.geteuid())
                    with _connect(broker_path,timeout) as s:
                        s.sendall(_packet('native_asr_guard_register',dict(handle=handle,operation_id=op.operation_id)))
                        response=_line(s)
                    if set(response)!={'status','data'} or response['status']!='ok' or type(response['data']) is not dict or set(response['data'])!={'token'}:
                        raise GuardDenied('registration_denied')
                    token=response['data']['token']
                    if not isinstance(token,str) or not re.fullmatch(r'[0-9a-f]{32}',token):raise GuardDenied('invalid_registration_token')
                    with _connect(broker_path,timeout) as s:
                        s.sendall(_packet('native_asr_guard_commit',dict(handle=handle,request=request,token=token)))
                        # The frozen 336 port says ready but does not specify a
                        # JSON envelope; this private candidate pins one exact
                        # shape for integration review with the Broker owner.
                        if _line(s)!={'status':'ready'}:raise GuardDenied('commit_not_ready')
                        commit_sent=True
                        send(s,token,fds)
                        return _line(s)
    except Exception as exc:
        if commit_sent:raise CompletionUnknown('commit_outcome_unknown') from exc
        raise
    finally:
        # Descriptor copies are closed only: never issue LOCK_UN.
        for fd in fds:os.close(fd)
