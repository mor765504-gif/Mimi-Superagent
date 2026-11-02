"""Gateway-only file upload/resource transport, preserving p34 TLS constraints.

The shared transport fixes its resource limit at 5 MiB. Keep this bounded
variant here until a separately owned shared transport parameter is available.
"""
import http.client
import json
import secrets
import socket
import ssl
import threading
import time
from adapters.p34_host.documents import LarkHTTP, _message_route, SECURITY_RESPONSE_HEADERS
from adapters.p34_host.http import remaining, resolve
from adapters.resources.download import _target, _public_ip
from .limits import ORIGINAL_PART_MAX_BYTES


class MoodleLarkHTTP(LarkHTTP):
    """Fixed TLS origin and API paths. No proxy, redirects or automatic retries."""
    def __init__(self):self.host='open.larksuite.com'
    def request(self,method,path,*,token=None,json_body=None,file=None):
        binary=method=='GET' and _message_route(path,resource=True)
        if (method,path) not in (('POST','/auth/v3/tenant_access_token/internal'),('POST','/im/v1/files'),('POST','/im/v1/messages?receive_id_type=chat_id'),('POST','/im/v1/messages')) and not (method=='GET' and (_message_route(path) or binary)):
            raise ValueError('lark_endpoint_rejected')
        limit=ORIGINAL_PART_MAX_BYTES if binary else 1000000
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

