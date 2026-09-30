"""Bounded public GET-only network. No proxy/cookie/auth/redirect/decompression.

DNS runs in a killable isolated subprocess under an absolute deadline. HTTP pins
numeric peers; TLS still authenticates the original hostname. A watchdog closes
sockets at the deadline, including header parsing and slow/drip body responses.
"""
import asyncio
from dataclasses import dataclass
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import math
import socket
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import urlencode, urlsplit
from adapters.resources.download import _target, _public_ip


def remaining(deadline):
    seconds=deadline-time.monotonic()
    if seconds<=0:raise TimeoutError('http_deadline')
    return seconds


def resolve(host,port,*,deadline):
    code='import socket,json,sys; print(json.dumps(list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(sys.argv[1],int(sys.argv[2]),type=socket.SOCK_STREAM)))))'
    try:
        proc=subprocess.run([sys.executable,'-I','-c',code,host,str(port)],env={},capture_output=True,
                            timeout=remaining(deadline),check=True)
        if len(proc.stdout)>65536:raise ValueError('dns_limit')
        values=json.loads(proc.stdout)
        if not isinstance(values,list) or len(values)>128:raise ValueError('dns_limit')
        remaining(deadline); return values
    except subprocess.TimeoutExpired:raise TimeoutError('dns_deadline') from None
    except (subprocess.SubprocessError,ValueError):raise ValueError('dns_unavailable') from None


class WireResponse:
    def __init__(self,response,connection,peer,watchdog):
        self.response,self.connection,self.peer_ip,self.watchdog=response,connection,peer,watchdog
        self.status=response.status; self.headers={}
        for key,value in response.getheaders():
            key=key.lower()
            # Duplicate headers (including framing headers) are rejected rather
            # than normalized by an injected client/proxy.
            if key in self.headers:raise ValueError('duplicate_headers')
            self.headers[key]=value
        if 'transfer-encoding' in self.headers and 'content-length' in self.headers:raise ValueError('ambiguous_framing')
        if self.headers.get('transfer-encoding','chunked').lower()!='chunked':raise ValueError('unsupported_framing')
        length=self.headers.get('content-length')
        if length is not None and (not length.isdecimal() or len(length)>20):raise ValueError('invalid_length')
        self.length=int(length) if length else None; self.count=0
        if response.status==200 and self.length is None and not response.chunked:raise ValueError('unframed_response')
    def read(self,n,*,deadline):
        self.connection.sock.settimeout(remaining(deadline)) if self.connection.sock is not None else None
        data=self.response.read(n); remaining(deadline); self.count+=len(data)
        if not data and self.length is not None and self.count!=self.length:raise ValueError('truncated_response')
        return data
    def close(self):
        self.watchdog.cancel(); self.response.close(); self.connection.close()


class PinnedTransport:
    """Implements the P4 resources transport contract, always GET, no redirects."""
    def open(self,url,*,pinned_ips,deadline,headers=None):
        parsed=urlsplit(url); port=parsed.port or (443 if parsed.scheme=='https' else 80)
        host=parsed.hostname
        if parsed.scheme not in ('https','http') or not host or parsed.username or parsed.password:raise ValueError('unsafe_url')
        headers=dict(headers or {})
        if any(k.lower() not in ('accept','x-github-api-version','user-agent') for k in headers):raise ValueError('http_headers_rejected')
        ip=pinned_ips[0]; family=socket.AF_INET6 if ipaddress.ip_address(ip).version==6 else socket.AF_INET
        raw=socket.socket(family,socket.SOCK_STREAM); raw.settimeout(remaining(deadline))
        holder=[raw]
        def abort():
            try:holder[0].shutdown(socket.SHUT_RDWR)
            except OSError:pass
        timer=threading.Timer(remaining(deadline),abort); timer.daemon=True; timer.start()
        conn=http.client.HTTPConnection(host,port,timeout=remaining(deadline))
        try:
            raw.connect((ip,port)); peer=raw.getpeername()[0]
            if parsed.scheme=='https':
                raw.settimeout(remaining(deadline))
                holder[0]=ssl.create_default_context().wrap_socket(raw,server_hostname=host)
            conn.sock=holder[0]
            path=parsed.path or '/'
            if parsed.query:path+='?'+parsed.query
            conn.request('GET',path,headers=dict(headers,**{'Accept-Encoding':'identity','Connection':'close','User-Agent':'AssistHub-P34/1'}))
            conn.sock.settimeout(remaining(deadline))
            response=conn.getresponse(); remaining(deadline)
            return WireResponse(response,conn,peer,timer)
        except Exception:
            timer.cancel(); conn.close(); holder[0].close(); raise


class PublicHTTP:
    def __init__(self,*,transport=None,resolver=resolve):
        self.transport=transport or PinnedTransport(); self.resolver=resolver
    def bytes(self,url,*,max_bytes=1500000,timeout_s=15,headers=None,domains=()):
        if type(max_bytes) is not int or not 0<max_bytes<=5*1024*1024 or not math.isfinite(timeout_s) or not 0<timeout_s<=120:raise ValueError('http_limits')
        if domains and urlsplit(url).hostname not in domains:raise ValueError('domain_policy')
        deadline=time.monotonic()+timeout_s
        pins=_target(url,self.resolver,deadline); remaining(deadline)
        options={'pinned_ips':pins,'deadline':deadline}
        if headers:options['headers']=headers
        response=self.transport.open(url,**options)
        try:
            remaining(deadline)
            if _public_ip(response.peer_ip) not in pins:raise ValueError('peer_mismatch')
            if response.status in (301,302,303,307,308):raise ValueError('redirect_blocked')
            h={k.lower():v for k,v in response.headers.items()}
            if len(h)!=len(response.headers) or h.get('content-encoding','identity').lower()!='identity':raise ValueError('encoded_or_duplicate_response')
            if 'transfer-encoding' in h and 'content-length' in h:raise ValueError('ambiguous_framing')
            length=h.get('content-length')
            if length is not None and (not length.isdecimal() or len(length)>20 or int(length)>max_bytes):raise ValueError('byte_limit')
            data=bytearray()
            while True:
                remaining(deadline)
                chunk=response.read(min(65536,max_bytes-len(data)+1),deadline=deadline)
                remaining(deadline)
                if not isinstance(chunk,bytes) or len(chunk)>min(65536,max_bytes-len(data)+1):raise ValueError('invalid_stream')
                if not chunk:break
                data.extend(chunk)
                if len(data)>max_bytes:raise ValueError('byte_limit')
            if length is not None and len(data)!=int(length):raise ValueError('truncated_response')
            return response.status,h,bytes(data)
        finally:response.close()


@dataclass(frozen=True)
class JSONResponse:
    status:int
    body:dict


class GitHubHTTP:
    def __init__(self,http):self.http=http
    def get(self,url,*,headers,timeout_s,max_bytes):
        if urlsplit(url).scheme!='https' or urlsplit(url).hostname!='api.github.com' or any(k.lower()=='authorization' for k in headers):raise ValueError('public_github_only')
        status,_,data=self.http.bytes(url,headers=headers,max_bytes=max_bytes,timeout_s=timeout_s,domains=('api.github.com',))
        return JSONResponse(status,json.loads(data) if status==200 else {})


class MetadataHTTP:
    def __init__(self,http):self.http=http
    def get(self,endpoint,params):
        if urlsplit(endpoint).scheme!='https' or urlsplit(endpoint).hostname not in ('openlibrary.org','archive.org'):raise ValueError('metadata_source_only')
        url=endpoint+('?' + urlencode(params,doseq=True) if params else '')
        status,_,body=self.http.bytes(url,domains=('openlibrary.org','archive.org'))
        if status!=200:raise ValueError('metadata_unavailable')
        result=json.loads(body)
        if not isinstance(result,dict):raise ValueError('metadata_invalid')
        return result


class Text(HTMLParser):
    def __init__(self):super().__init__(convert_charrefs=True); self.parts=[]; self.hidden=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript'):self.hidden+=1
        if tag in ('p','br','div','h1','h2','li'):self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript'):self.hidden=max(0,self.hidden-1)
    def handle_data(self,data):
        if not self.hidden:self.parts.append(data)


class PublicTextPort:
    def __init__(self,http):self.http=http
    async def fetch_public_text(self,url,*,max_bytes,timeout_s):
        status,headers,body=await asyncio.to_thread(self.http.bytes,url,max_bytes=max_bytes,timeout_s=timeout_s)
        if status!=200:raise ValueError('public_text_unavailable')
        kind=headers.get('content-type','text/plain').split(';')[0].lower()
        if kind not in ('text/plain','text/html','application/json','text/markdown'):raise ValueError('text_type_required')
        text=body.decode('utf-8')
        if kind=='text/html':
            parser=Text(); parser.feed(text); text=''.join(parser.parts)
        if len(text.encode())>max_bytes:raise ValueError('text_limit')
        return {'url':url,'text':text}
