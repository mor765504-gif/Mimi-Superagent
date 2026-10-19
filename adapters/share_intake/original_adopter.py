"""One local capability: read-only FD -> Core-verified original adoption.

The network daemon keeps its UID/private stage. This separate trusted process
has no provider/LLM/Lark client, accepts one configured peer UID, and never
accepts an input path, Core operation, credentials, owner or delivery target.
SCM_RIGHTS transfers an already-open regular file, not inline/base64 content.
"""
import argparse
import array
import ctypes
import hashlib
import json
import logging
import os
from pathlib import Path
import socket
import socketserver
import stat
import struct
import time
import uuid

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
from adapters.link_intake.contracts import safe_url
from adapters.link_intake.fetch import fingerprint, private_root

MAX_REQUEST=8192
MAX_FILE=100*1024*1024
SOURCES=frozenset(('bilibili','douyin','youtube','x','reddit','xiaohongshu',
                   'instagram','tiktok','wechat','chatgpt','claude','gemini','claude_artifact'))


def peer_uid(conn):
    if hasattr(socket,'SO_PEERCRED'):
        return struct.unpack('3i',conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
    # Darwin/BSD equivalent; never trust a caller-provided identity.
    uid,gid=ctypes.c_uint(),ctypes.c_uint()
    libc=ctypes.CDLL(None,use_errno=True)
    if libc.getpeereid(conn.fileno(),ctypes.byref(uid),ctypes.byref(gid))!=0:
        raise PermissionError('peer_identity_unavailable')
    return uid.value


def _json_line(value):
    body=(json.dumps(value,ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8')
    if len(body)>MAX_REQUEST:raise ValueError('request_too_large')
    return body


def _unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('duplicate_field')
        result[key]=value
    return result


def _receive(conn):
    fds=[];deadline=time.monotonic()+10
    try:
        body,controls,flags,_=conn.recvmsg(MAX_REQUEST+1,socket.CMSG_SPACE(8))
        for level,kind,data in controls:
            if level!=socket.SOL_SOCKET or kind!=socket.SCM_RIGHTS:raise ValueError('invalid_control')
            values=array.array('i');values.frombytes(data[:len(data)-len(data)%values.itemsize]);fds.extend(values)
        if flags & (socket.MSG_CTRUNC | getattr(socket,'MSG_TRUNC',0)):raise ValueError('truncated_request')
        while not body.endswith(b'\n') and len(body)<=MAX_REQUEST:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise ValueError('request_deadline')
            conn.settimeout(remaining)
            part=conn.recv(min(4096,MAX_REQUEST+1-len(body)))
            if not part:raise ValueError('incomplete_request')
            body+=part
        if len(body)>MAX_REQUEST or len(fds)!=1 or body.count(b'\n')!=1:raise ValueError('invalid_request')
        request=json.loads(body,object_pairs_hook=_unique_object)
        fd=fds.pop();os.set_inheritable(fd,False)
        return request,fd
    finally:
        for fd in fds:os.close(fd)


def _request(value):
    if (not isinstance(value,dict) or set(value)!={'sha256','bytes','declared_mime','original_name','source_ref'}
            or type(value['bytes']) is not int or not 0<value['bytes']<=MAX_FILE
            or type(value['sha256']) is not str or len(value['sha256'])!=64
            or any(c not in '0123456789abcdef' for c in value['sha256'])
            or type(value['declared_mime']) is not str or len(value['declared_mime'])>128):
        raise ValueError('invalid_request')
    name=value['original_name']
    if name is not None and (type(name) is not str or not name or len(name)>512
            or any(ord(c)<32 or c in '/\\' for c in name)):
        raise ValueError('invalid_original_name')
    source=value['source_ref']
    if (not isinstance(source,dict) or set(source)!={'source','source_id','url','access'}
            or source['source'] not in SOURCES or source['access']!='public'
            or type(source['source_id']) is not str or not source['source_id'] or len(source['source_id'])>512):
        raise ValueError('public_source_required')
    safe_url(source['url'])
    return value


class AdoptionBroker:
    def __init__(self,core,staging_dir,*,allowed_uid,max_bytes=MAX_FILE):
        if type(allowed_uid) is not int or allowed_uid<0:raise ValueError('allowed_uid_required')
        if type(max_bytes) is not int or not 0<max_bytes<=MAX_FILE:raise ValueError('invalid_limit')
        self.core,self.root,self.allowed_uid,self.max_bytes=core,Path(staging_dir),allowed_uid,max_bytes
        root=private_root(self.root);self.root_identity=fingerprint(os.fstat(root))[:2];os.close(root)

    def _adopt(self,fd,request):
        import fcntl
        before=os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=self.allowed_uid
                or before.st_size!=request['bytes'] or before.st_size>self.max_bytes
                or fcntl.fcntl(fd,fcntl.F_GETFL)&os.O_ACCMODE!=os.O_RDONLY):
            raise ValueError('invalid_input_descriptor')
        root=private_root(self.root);name='stage-'+uuid.uuid4().hex;keep=False;started=False
        try:
            if fingerprint(os.fstat(root))[:2]!=self.root_identity:raise ValueError('stage_root_changed')
            out=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=root)
            digest=hashlib.sha256();total=0
            with os.fdopen(out,'wb') as target:
                while chunk:=os.pread(fd,min(65536,request['bytes']-total+1),total):
                    total+=len(chunk)
                    if total>request['bytes']:raise ValueError('input_changed')
                    digest.update(chunk);target.write(chunk)
                target.flush();os.fsync(target.fileno())
            if (total!=request['bytes'] or digest.hexdigest()!=request['sha256']
                    or fingerprint(os.fstat(fd))!=fingerprint(before)):
                raise ValueError('input_changed')
            args={k:request[k] for k in ('declared_mime','original_name','source_ref')}
            args['staged_name']=name
            keep=True  # once Core may have seen it, uncertainty must preserve it
            started=True
            try:result=self.core.service('materials','adopt_original',args)
            except CoreError:
                keep=False;raise
            except Exception as exc:
                raise CoreUnavailable('adoption_unknown_no_resend') from exc
            if (not isinstance(result,dict) or set(result)!={'sha256','bytes','media_type','blob_ref'}
                    or result['sha256']!=request['sha256'] or result['blob_ref']!=request['sha256']
                    or type(result['bytes']) is not int or result['bytes']!=request['bytes']
                    or result['media_type']!=request['declared_mime']):
                raise CoreUnavailable('adoption_receipt_mismatch')
            keep=False
            return result
        finally:
            try:
                if not keep:
                    try:os.unlink(name,dir_fd=root)
                    except FileNotFoundError:pass
                    except OSError as exc:
                        if started:raise CoreUnavailable('adoption_cleanup_unknown') from exc
                        raise
                else:
                    logging.warning('original adoption uncertain; stage=%s sha256=%s',name,request['sha256'])
            finally:os.close(root)

    def handle(self,conn):
        fd=None;conn.settimeout(10)
        try:
            if peer_uid(conn)!=self.allowed_uid:raise PermissionError('peer_not_allowed')
            request,fd=_receive(conn);request=_request(request)
            result=self._adopt(fd,request)
            response={'status':'ok','result':result}
        except CoreUnavailable:
            response={'status':'unknown','reason':'adoption_unknown_no_resend'}
        except Exception:
            response={'status':'rejected','reason':'adoption_rejected'}
        finally:
            if fd is not None:os.close(fd)
        conn.sendall(_json_line(response))


class AdoptionServer(socketserver.UnixStreamServer):
    def __init__(self,path,broker):
        self.broker=broker
        class Handler(socketserver.BaseRequestHandler):
            def handle(self):self.server.broker.handle(self.request)
        super().__init__(path,Handler)
        os.chmod(path,0o660)


class AdoptionClient:
    """Privileged host port with no generic Core forwarding method."""
    def __init__(self,socket_path,staging_dir,timeout=30):
        self.socket_path,self.root,self.timeout=str(socket_path),Path(staging_dir),timeout

    def adopt_staged(self,stage,args):
        if (set(args)!={'staged_name','declared_mime','original_name','source_ref'}
                or args['staged_name']!=stage.name or len(stage.name)!=38
                or not stage.name.startswith('stage-') or any(c not in '0123456789abcdef' for c in stage.name[6:])):
            raise CoreError('SERVICE_REJECTED','invalid_staged_ref')
        root=private_root(self.root);fd=None
        try:
            fd=os.open(stage.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root)
            if fingerprint(os.fstat(fd))!=stage.fingerprint:
                raise CoreError('SERVICE_REJECTED','stage_changed')
            request={k:args[k] for k in ('declared_mime','original_name','source_ref')}
            request.update(sha256=stage.sha256,bytes=stage.bytes)
            with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
                conn.settimeout(self.timeout);conn.connect(self.socket_path)
                payload=_json_line(request)
                sent=conn.sendmsg([payload],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))])
                if sent<len(payload):conn.sendall(payload[sent:])
                body=b''
                while not body.endswith(b'\n') and len(body)<=MAX_REQUEST:
                    part=conn.recv(4096)
                    if not part:raise CoreUnavailable('adopter_closed')
                    body+=part
            if len(body)>MAX_REQUEST or body.count(b'\n')!=1:raise CoreUnavailable('invalid_adopter_response')
            reply=json.loads(body,object_pairs_hook=_unique_object)
            if reply.get('status')=='rejected':raise CoreError('SERVICE_REJECTED','adoption_rejected')
            if reply.get('status')!='ok':raise CoreUnavailable('adoption_unknown_no_resend')
            result=reply['result']
            # The host still needs its own verified bytes: Core's new blob is
            # owner-only under a different UID. Keep this stage until snapshot
            # export/local derivation finish; the host owns confirmed cleanup.
            if (type(result.get('bytes')) is not int or result.get('sha256')!=stage.sha256 or result.get('bytes')!=stage.bytes
                    or result.get('media_type')!=args['declared_mime'] or result.get('blob_ref')!=stage.sha256):
                raise CoreUnavailable('adoption_receipt_mismatch')
            return result
        except CoreError:raise
        except CoreUnavailable:raise
        except Exception as exc:raise CoreUnavailable('adopter_unavailable') from exc
        finally:
            if fd is not None:os.close(fd)
            os.close(root)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket',required=True);parser.add_argument('--core-host-socket',required=True)
    parser.add_argument('--core-stage',required=True);parser.add_argument('--worker-uid',required=True,type=int)
    args=parser.parse_args()
    broker=AdoptionBroker(CoreClient(args.core_host_socket),args.core_stage,allowed_uid=args.worker_uid)
    with AdoptionServer(args.socket,broker) as server:server.serve_forever()


if __name__=='__main__':main()
