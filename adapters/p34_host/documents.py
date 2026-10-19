"""Current-chat Lark files. Private durable send claim; strict GET readback.

Credentials are read exclusively from a dedicated env file, never inherited env.
Any ambiguous send remains unknown and is never resent, including after restart.
"""
import hashlib
import http.client
import json
import re
import secrets
import socket
import ssl
import threading
import time
from urllib.parse import quote, unquote
from .http import remaining, resolve
from adapters.resources.download import _target, _public_ip
from .private import directory, read_secure, locked, load_json, write_json


# Repeated telemetry/cache headers (e.g. Lark's Server-Timing) do not affect
# decoding. Reject ambiguity only for framing, representation and redirect fields.
SECURITY_RESPONSE_HEADERS=frozenset({
    'content-length','transfer-encoding','content-encoding','content-type',
    'content-range','location','connection','trailer',
})

DOCUMENT_LIMIT=5*1024*1024
_SEGMENT=r'(?:[A-Za-z0-9_.~-]|%[0-9A-F]{2})+'


def _message_route(path,*,resource=False):
    pattern='/im/v1/messages/('+_SEGMENT+')'
    if resource:pattern+='/resources/('+_SEGMENT+')\\?type=file'
    match=re.fullmatch(pattern,path)
    if not match:return False
    for segment in match.groups():
        decoded=unquote(segment)
        if (decoded in ('.','..') or any(c in '/\\' or ord(c)<32 or ord(c)==127 for c in decoded)
                or quote(decoded,safe='')!=segment):return False
    return True


class LarkHTTP:
    """Fixed TLS origin and API paths. No proxy, redirects or automatic retries."""
    def __init__(self):self.host='open.larksuite.com'
    def request(self,method,path,*,token=None,json_body=None,file=None):
        binary=method=='GET' and _message_route(path,resource=True)
        if (method,path) not in (('POST','/auth/v3/tenant_access_token/internal'),('POST','/im/v1/files'),('POST','/im/v1/messages?receive_id_type=chat_id'),('POST','/im/v1/messages')) and not (method=='GET' and (_message_route(path) or binary)):
            raise ValueError('lark_endpoint_rejected')
        limit=DOCUMENT_LIMIT if binary else 1000000
        deadline=time.monotonic()+30
        pins=_target('https://'+self.host,resolve,deadline); ip=pins[0]
        conn=http.client.HTTPConnection(self.host,443,timeout=remaining(deadline))
        raw=socket.socket(socket.AF_INET6 if ':' in ip else socket.AF_INET,socket.SOCK_STREAM)
        raw.settimeout(remaining(deadline)); holder=[raw]
        def abort():
            try:holder[0].shutdown(socket.SHUT_RDWR)
            except OSError:pass
        timer=threading.Timer(remaining(deadline),abort); timer.daemon=True; timer.start()
        try:
            raw.connect((ip,443))
            if _public_ip(raw.getpeername()[0]) not in pins:raise ValueError('lark_peer_mismatch')
            holder[0]=ssl.create_default_context().wrap_socket(raw,server_hostname=self.host); conn.sock=holder[0]
            headers={'Connection':'close','Accept-Encoding':'identity'}
            if token:headers['Authorization']='Bearer '+token
            if file is not None:
                content,media_type,name=file
                boundary='p34-'+secrets.token_hex(24)
                fields=(('file_type','pdf' if media_type=='application/pdf' else 'stream'),('file_name',name))
                body=b''
                for key,value in fields:
                    body+=('--'+boundary+'\r\nContent-Disposition: form-data; name="'+key+'"\r\n\r\n'+value+'\r\n').encode()
                body+=('--'+boundary+'\r\nContent-Disposition: form-data; name="file"; filename="'+name+'"\r\nContent-Type: '+media_type+'\r\n\r\n').encode()+content+('\r\n--'+boundary+'--\r\n').encode()
                headers['Content-Type']='multipart/form-data; boundary='+boundary
            else:
                body=json.dumps(json_body).encode() if json_body is not None else None
                headers['Content-Type']='application/json; charset=utf-8'
            conn.request(method,'/open-apis'+path,body=body,headers=headers)
            response=conn.getresponse(); remaining(deadline)
            h={}
            for key,value in response.getheaders():
                key=key.lower()
                if key in h:
                    if key in SECURITY_RESPONSE_HEADERS:raise ValueError('lark_duplicate_headers')
                    continue  # Retain the first unrelated header; never concatenate.
                h[key]=value
            if response.status!=200 or h.get('content-encoding','identity')!='identity':raise ValueError('lark_http_unavailable')
            if 'transfer-encoding' in h and 'content-length' in h:raise ValueError('lark_ambiguous_framing')
            if h.get('transfer-encoding','chunked').lower()!='chunked':raise ValueError('lark_ambiguous_framing')
            length=h.get('content-length')
            if length is not None and (not length.isdecimal() or len(length)>20):raise ValueError('lark_invalid_length')
            if not response.chunked and response.length is None:raise ValueError('lark_unframed_response')
            if length is not None and int(length)>limit:raise ValueError('lark_response_limit')
            initial=response.length
            data=response.read(limit+1); remaining(deadline)
            if len(data)>limit or initial is not None and len(data)!=initial:raise ValueError('lark_response_limit_or_truncation')
            if binary:return data
            value=json.loads(data)
            if not isinstance(value,dict):raise ValueError('lark_invalid_response')
            return value
        finally:timer.cancel(); conn.close(); holder[0].close()


class LarkDocuments:
    def __init__(self,*,chat,credential_file,state_dir,transport=None,cancelled=lambda:False):
        if not isinstance(chat,str) or not chat:raise ValueError('current_chat_required')
        values={}
        for line in read_secure(credential_file).decode().splitlines():
            if not line.strip() or line.lstrip().startswith('#'):continue
            key,sep,value=line.partition('=')
            if not sep or key in values or key not in ('P34_LARK_APP_ID','P34_LARK_APP_SECRET'):raise ValueError('dedicated_lark_env_invalid')
            values[key]=value.strip()
        if set(values)!={'P34_LARK_APP_ID','P34_LARK_APP_SECRET'} or not all(values.values()):raise ValueError('dedicated_lark_credentials_required')
        self.credentials=values; self.chat=chat; self.root=directory(state_dir)
        self.transport=transport or LarkHTTP(); self.cancelled=cancelled
    def _path(self,did):
        if not isinstance(did,str) or not 0<len(did)<=256:raise ValueError('delivery_identity_required')
        return self.root/(hashlib.sha256(did.encode()).hexdigest()+'.json')
    def _check(self):
        if self.cancelled():raise ValueError('turn_cancelled')
    def _request(self,method,path,**kwargs):
        auth=self.transport.request('POST','/auth/v3/tenant_access_token/internal',json_body={
            'app_id':self.credentials['P34_LARK_APP_ID'],'app_secret':self.credentials['P34_LARK_APP_SECRET']})
        token=auth.get('tenant_access_token')
        if auth.get('code')!=0 or not isinstance(token,str) or not token:raise ValueError('lark_auth_unavailable')
        # Cancellation can race with token retrieval. GET readback remains allowed.
        if method!='GET':self._check()
        r=self.transport.request(method,path,token=token,**kwargs)
        if method=='GET' and _message_route(path,resource=True):
            if not isinstance(r,bytes) or len(r)>DOCUMENT_LIMIT:raise ValueError('lark_resource_unconfirmed')
            return r
        if r.get('code')!=0 or not isinstance(r.get('data'),dict):raise ValueError('lark_operation_unconfirmed')
        return r['data']
    def upload_document(self,content,media_type,delivery_id):
        self._check()
        if not isinstance(content,bytes) or not 0<len(content)<=5*1024*1024 or media_type not in ('application/pdf','application/epub+zip'):raise ValueError('document_limit_or_type')
        path=self._path(delivery_id); sha=hashlib.sha256(content).hexdigest()
        with locked(self.root):
            if path.exists():
                old=load_json(path)
                if old['sha']!=sha or old['chat']!=self.chat:raise ValueError('upload_payload_conflict')
                return old['file_key']
            data=self._request('POST','/im/v1/files',file=(content,media_type,'ebook.pdf' if media_type=='application/pdf' else 'ebook.epub'))
            key=data.get('file_key')
            if not isinstance(key,str) or not key:raise ValueError('file_upload_unconfirmed')
            write_json(path,{'chat':self.chat,'sha':sha,'file_key':key,'status':'uploaded','message_id':None})
            return key
    def send_document(self,file_id,chat,delivery_id):
        from adapters.notify.factory import get_notifier
        # The Lark backend consumes the already-uploaded opaque file key. Its
        # callback retains the original journal, UUID, wire body and readback.
        notifier=get_notifier(environ={},file_sender=self._send_document_lark)
        from adapters.lark_status.lark import LarkUnknown
        try:notifier.send_file(file_id,to='chat:'+chat,dedupe_key=delivery_id)
        except LarkUnknown:
            if notifier.file_receipt is None:raise
        return notifier.file_receipt

    def _send_document_lark(self,file_id,chat,delivery_id):
        if chat!=self.chat:raise ValueError('current_chat_only')
        self._check(); path=self._path(delivery_id)
        with locked(self.root):
            state=load_json(path)
            if state['chat']!=chat or state['file_key']!=file_id:raise ValueError('delivery_payload_conflict')
            if state['status'] in ('sent','unknown'):return {'status':state['status'],'message_id':state['message_id']}
            state['status']='unknown'; write_json(path,state)
            self._check()
            data=self._request('POST','/im/v1/messages?receive_id_type=chat_id',json_body={
                'receive_id':chat,'msg_type':'file','content':json.dumps({'file_key':file_id}),
                'uuid':hashlib.sha256(delivery_id.encode()).hexdigest()[:32]})
            mid=data.get('message_id')
            if not isinstance(mid,str) or not mid:raise ValueError('send_unconfirmed')
            state['message_id']=mid; write_json(path,state)
        return self.readback(delivery_id,chat)
    def readback(self,delivery_id,chat):
        if chat!=self.chat:raise ValueError('current_chat_only')
        path=self._path(delivery_id)
        with locked(self.root):
            state=load_json(path)
            if state['chat']!=chat:raise ValueError('readback_chat_mismatch')
            mid=state['message_id']
            if not mid:return {'status':'unknown','message_id':None}
            try:data=self._request('GET','/im/v1/messages/'+quote(mid,safe=''))
            except (ValueError,OSError,http.client.HTTPException):return {'status':'unknown','message_id':mid}
            items=data.get('items',[])
            match=None
            for item in items:
                try:
                    if item['message_id']!=mid or item['chat_id']!=chat or item['msg_type']!='file':continue
                    key=json.loads(item['body']['content'])['file_key']
                    if not isinstance(key,str) or not key:continue
                    if key==state['file_key']:match='file_key'
                    else:
                        resource='/im/v1/messages/'+quote(mid,safe='')+'/resources/'+quote(key,safe='')+'?type=file'
                        if not _message_route(resource,resource=True):continue
                        content=self._request('GET',resource)
                        if hashlib.sha256(content).hexdigest()!=state['sha']:return {'status':'unknown','message_id':mid}
                        match='content_sha256'
                except (ValueError,KeyError,TypeError,OSError,http.client.HTTPException):
                    return {'status':'unknown','message_id':mid}
                if match:break
            if not match:return {'status':'unknown','message_id':mid}
            state['status']='sent'; write_json(path,state)
            evidence='message_chat_file_matched' if match=='file_key' else 'message_chat_file_content_sha256_matched'
            return {'status':'sent','message_id':mid,'evidence':{'readback':evidence,'match':match,'delivery_id':delivery_id,
                    'chat_id':chat,'message_id':mid,'evidence_ref':'lark:message:'+mid}}


class OutboxDocuments:
    """Current-chat files with durable enqueue claims and gateway receipt readback.

    Inbound paths are supplied by trusted Hermes event media_urls, after the
    WeCom adapter has decrypted/cached them. No URL fetch or cache-directory scan.
    """
    backend = 'wecom'

    def __init__(self, *, chat, state_dir, notifier, cancelled=lambda:False, media_paths=(), recipient=None, receipt_chat=None):
        if not isinstance(chat,str) or not chat: raise ValueError('current_chat_required')
        from pathlib import Path
        self.chat, self.root, self.notifier = chat, directory(Path(state_dir)/'wecom'), notifier
        self.cancelled = cancelled
        self.recipient = recipient or 'chat:'+chat
        self.receipt_chat = receipt_chat or chat
        if self.recipient not in ('owner','chat:'+chat):raise ValueError('current_chat_only')
        self.media_paths = frozenset(str(p) for p in media_paths)

    _path = LarkDocuments._path
    _check = LarkDocuments._check

    def _store_media(self, content, name):
        import os
        import tempfile
        from pathlib import Path
        # Shared bytes are outside the private delivery journal: gateway runs
        # as another UID. Provision the spool ancestors/group at deployment.
        root = self.notifier.spool_dir / 'media'
        group = self.notifier.spool_dir.stat().st_gid
        try:
            root.mkdir(mode=0o770)
        except FileExistsError:
            pass
        else:
            os.chown(root, -1, group)
            os.chmod(root, 0o770)
        import stat
        info=root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_gid!=group
                or info.st_mode & 0o070 != 0o070 or info.st_mode & 0o007):
            raise ValueError('shared_media_directory_required')
        sha = hashlib.sha256(content).hexdigest()
        target = root / sha
        if target.exists():
            import stat
            info=target.lstat()
            if not stat.S_ISREG(info.st_mode) or target.read_bytes()!=content:
                raise ValueError('media_payload_conflict')
            if not info.st_mode & stat.S_IRGRP: raise ValueError('media_not_group_readable')
            return str(target.absolute())
        fd, tmp = tempfile.mkstemp(prefix='.media-', dir=root)
        try:
            with os.fdopen(fd,'wb') as f:
                os.fchown(f.fileno(),-1,group);os.fchmod(f.fileno(),0o660)
                f.write(content);f.flush();os.fsync(f.fileno())
            os.replace(tmp,target)
            d=os.open(root,os.O_RDONLY)
            try:os.fsync(d)
            finally:os.close(d)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        return str(target.absolute())

    def upload_document(self, content, media_type, delivery_id):
        if media_type not in ('application/pdf','application/epub+zip') or not isinstance(content,bytes) or not 0<len(content)<=DOCUMENT_LIMIT:
            raise ValueError('document_limit_or_type')
        return self.upload_file(content,media_type,'ebook.pdf' if media_type=='application/pdf' else 'ebook.epub',delivery_id)

    def upload_file(self, content, media_type, name, delivery_id):
        from pathlib import Path
        if (not isinstance(content,bytes) or not 0<len(content)<=20_000_000 or
                not isinstance(name,str) or Path(name).name!=name or name in ('','.','..')
                or len(name.encode())>200 or any(ord(c)<32 or c in '\\"' for c in name)):
            raise ValueError('file_limit_or_name')
        self._check();path=self._path(delivery_id);sha=hashlib.sha256(content).hexdigest()
        with locked(self.root):
            if path.exists():
                state=load_json(path)
                if (state['sha']!=sha or state['chat']!=self.chat or state['filename']!=name
                    or state.get('recipient','chat:'+self.chat)!=self.recipient
                    or state.get('receipt_chat',self.chat)!=self.receipt_chat):
                    raise ValueError('upload_payload_conflict')
                return state['file_key']
            local=self._store_media(content,name)
            write_json(path,dict(chat=self.chat,sha=sha,file_key=local,filename=name,status='uploaded',message_id=None,
                                  recipient=self.recipient,receipt_chat=self.receipt_chat))
            return local

    def send_document(self, file_id, chat, delivery_id):
        if chat!=self.chat:raise ValueError('current_chat_only')
        self._check()
        with locked(self.root):
            path=self._path(delivery_id);state=load_json(path)
            if (state['chat']!=chat or state['file_key']!=file_id
                or state.get('recipient','chat:'+chat)!=self.recipient
                or state.get('receipt_chat',chat)!=self.receipt_chat):raise ValueError('delivery_payload_conflict')
            if state['status']=='uploaded':
                # Claim before enqueue. An uncertain local publish is never
                # automatically replayed (same as the legacy remote fence).
                state['status']='unknown';write_json(path,state)
                self._check()
                from pathlib import Path
                if hashlib.sha256(Path(file_id).read_bytes()).hexdigest()!=state['sha']:
                    raise ValueError('staged_file_integrity_failed')
                state['message_id']=self.notifier.send_file(file_id,state['filename'],to=self.recipient,dedupe_key=delivery_id)
                write_json(path,state)
        return self.readback(delivery_id,chat)

    def readback(self, delivery_id, chat):
        from adapters.notify.receipts import read_receipt
        if chat!=self.chat:raise ValueError('current_chat_only')
        with locked(self.root):
            path=self._path(delivery_id);state=load_json(path)
            if (state['chat']!=chat or state.get('recipient','chat:'+chat)!=self.recipient
                or state.get('receipt_chat',chat)!=self.receipt_chat):raise ValueError('readback_chat_mismatch')
            mid=state['message_id']
            if not mid:return {'status':'unknown','message_id':None}
            receipt=read_receipt(mid,self.notifier.spool_dir)
            if receipt and (receipt.get('to')!=self.recipient or receipt.get('dedupe_key')!=delivery_id
                            or receipt.get('source')!=self.notifier.source):
                raise ValueError('receipt_binding_mismatch')
            if receipt and receipt['status']=='deduplicated':
                receipt=read_receipt(receipt.get('duplicate_of'),self.notifier.spool_dir)
                if not receipt or receipt.get('to')!=self.recipient or receipt.get('dedupe_key')!=delivery_id or receipt.get('source')!=self.notifier.source:
                    return {'status':'unknown','message_id':mid}
            if receipt and receipt['status'] in ('failed','rejected'):
                state['status']='failed';write_json(path,state)
                return {'status':'failed','message_id':mid}
            # wecom_outbox/consumer.py:140-146,407-408,432: to retains "owner",
            # while chat_id is the resolved owner userid (not inbound DM chatid).
            if not receipt or receipt['status']!='sent' or receipt.get('chat_id')!=self.receipt_chat:
                return {'status':'unknown','message_id':mid}
            state['status']='sent';write_json(path,state)
            return {'status':'sent','message_id':mid,'evidence':dict(delivery_id=delivery_id,chat_id=chat,
                message_id=mid,readback='outbox_receipt',match='outbox_id',evidence_ref='wecom:outbox:'+mid)}

    def download_resource(self, local_path):
        """Read one host-bound decrypted attachment, never arbitrary local paths."""
        import os
        import stat
        from pathlib import Path
        self._check()
        if (not isinstance(local_path,str) or local_path not in self.media_paths
                or not Path(local_path).is_absolute() or '..' in Path(local_path).parts
                or any(p.is_symlink() for p in (Path(local_path),*Path(local_path).parents))):
            raise ValueError('host_cached_media_required')
        fd=os.open(local_path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,'rb') as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0<info.st_size<=20*1024*1024:
                raise ValueError('cached_media_limit')
            data=f.read(20*1024*1024+1)
            if len(data)!=info.st_size:raise ValueError('cached_media_changed')
        return data
