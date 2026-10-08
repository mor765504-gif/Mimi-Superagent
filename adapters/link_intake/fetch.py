"""Bounded streaming into private staging, DNS checked and pinned at every hop.

Default transport bypasses environment proxies and urllib automatic redirects.
Injected DNS/transport ports are privileged host dependencies, never model JSON.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import http.client
import ipaddress
import os
from pathlib import Path
import socket
import ssl
import stat
import uuid
from urllib.parse import urljoin
from .contracts import Candidate, ContractError, safe_url, instant

class FetchError(ValueError):
    """Legacy reason/args plus safe HTTP metadata; no response data retained.

    Only literal integers in 100..599 survive. No string/numeric coercion.
    Existing non-HTTP refusals carry None and keep their legacy text/type.
    """
    def __init__(self,*args,http_status=None):
        super().__init__(*args)
        self.http_status=http_status if type(http_status) is int and 100<=http_status<=599 else None

def fingerprint(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)

def private_root(root):
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    info=os.fstat(fd)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode)&0o077:
        os.close(fd); raise FetchError('staging_not_private')
    return fd

@dataclass(frozen=True)
class VerifiedStage:
    name: str
    sha256: str
    bytes: int
    fingerprint: tuple
    fetched_at: str

class _Response:
    def __init__(self,response,connection):
        self.response=response; self.connection=connection
        self.status=response.status; self.headers={k.lower():v for k,v in response.getheaders()}
    def read(self,size): return self.response.read(size)
    def close(self):
        try: self.response.close()
        finally: self.connection.close()

class PinnedHTTPTransport:
    def __init__(self,timeout=30): self.timeout=timeout
    def open(self,url,addresses):
        parsed=safe_url(url,ephemeral=True)
        host=parsed.hostname.encode('idna').decode('ascii')
        port=parsed.port or (443 if parsed.scheme=='https' else 80)
        # Do not permit http.client to resolve the hostname a second time.
        connection=http.client.HTTPConnection(host,port,timeout=self.timeout)
        sock=None
        try:
            sock=socket.create_connection((addresses[0],port),timeout=self.timeout)
            if parsed.scheme=='https':
                sock=ssl.create_default_context().wrap_socket(sock,server_hostname=host)
            connection.sock=sock
            target=parsed.path or '/'
            if parsed.query: target+='?'+parsed.query
            connection.request('GET',target,headers={'Accept-Encoding':'identity','Connection':'close'})
            return _Response(connection.getresponse(),connection)
        except Exception:
            connection.close()
            if sock is not None: sock.close()
            raise

def system_resolver(host,port):
    return tuple({row[4][0] for row in socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)})

class SecureFetcher:
    def __init__(self,staging_dir,*,resolver=system_resolver,transport=None,clock=None,
                 max_bytes=100*1024*1024,max_redirects=5):
        self.root=Path(staging_dir)
        fd=private_root(self.root); self.root_identity=fingerprint(os.fstat(fd))[:2]; os.close(fd)
        if type(max_bytes) is not int or max_bytes<=0 or type(max_redirects) is not int or not 0<=max_redirects<=10:
            raise ValueError('fetch_limits_invalid')
        self.resolver=resolver; self.transport=transport or PinnedHTTPTransport()
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.max_bytes=max_bytes; self.max_redirects=max_redirects
    def _root_fd(self):
        fd=private_root(self.root)
        if fingerprint(os.fstat(fd))[:2]!=self.root_identity:
            os.close(fd); raise FetchError('staging_changed')
        return fd
    def _addresses(self,url):
        try:
            parsed=safe_url(url,ephemeral=True)
            host=parsed.hostname.encode('idna').decode('ascii')
            port=parsed.port or (443 if parsed.scheme=='https' else 80)
            try: ipaddress.ip_address(host); addresses=(host,)
            except ValueError: addresses=tuple(self.resolver(host,port))
            if not addresses: raise FetchError('unsafe_address')
            for value in addresses:
                ip=ipaddress.ip_address(value)
                if not ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved or '%' in value:
                    raise FetchError('unsafe_address')
                if isinstance(ip,ipaddress.IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo):
                    raise FetchError('unsafe_address')
            return addresses
        except FetchError: raise
        except (ContractError,ValueError,OSError,UnicodeError) as exc:
            raise FetchError('unsafe_url_or_dns') from exc
    def fetch(self,candidate,url):
        if not isinstance(candidate,Candidate): raise FetchError('candidate_required')
        if self.clock()>=instant(candidate.expires_at): raise FetchError('candidate_expired')
        response=None; root_fd=None; name=None; completed=False
        try:
            for hop in range(self.max_redirects+1):
                addresses=self._addresses(url)
                response=self.transport.open(url,addresses)
                if response.status not in (301,302,303,307,308): break
                location=response.headers.get('location')
                response.close(); response=None
                if not isinstance(location,str) or not location: raise FetchError('redirect_invalid')
                if hop==self.max_redirects: raise FetchError('redirect_limit')
                next_url=urljoin(url,location)
                if safe_url(url,ephemeral=True).scheme=='https' and safe_url(next_url,ephemeral=True).scheme!='https':
                    # Refuse downgrade even if the redirect target is otherwise public.
                    self._addresses(next_url)
                    raise FetchError('redirect_downgrade')
                url=next_url
            if response.status!=200: raise FetchError('http_failed',http_status=response.status)
            if response.headers.get('content-encoding','identity').lower()!='identity':
                raise FetchError('encoding_unsupported')
            length=response.headers.get('content-length')
            if length is not None:
                if not isinstance(length,str) or not length.isascii() or not length.isdecimal(): raise FetchError('length_invalid')
                length=int(length)
                if not 0<length<=self.max_bytes: raise FetchError('size_limit')
            root_fd=self._root_fd(); name='stage-'+uuid.uuid4().hex
            fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=root_fd)
            digest=hashlib.sha256(); total=0
            with os.fdopen(fd,'wb') as output:
                while True:
                    chunk=response.read(min(65536,self.max_bytes-total+1))
                    if not chunk: break
                    if not isinstance(chunk,bytes): raise FetchError('invalid_stream')
                    total+=len(chunk)
                    if total>self.max_bytes: raise FetchError('size_limit')
                    output.write(chunk); digest.update(chunk)
                if total==0 or (length is not None and total!=length): raise FetchError('length_mismatch')
                if self.clock()>=instant(candidate.expires_at): raise FetchError('candidate_expired')
                output.flush(); os.fsync(output.fileno()); info=os.fstat(output.fileno())
            os.fsync(root_fd)
            stage=VerifiedStage(name,digest.hexdigest(),total,fingerprint(info),self.clock().isoformat())
            completed=True; return stage
        except FetchError: raise
        except Exception as exc: raise FetchError('download_failed') from exc
        finally:
            if response is not None: response.close()
            if root_fd is not None:
                try:
                    if name is not None and not completed: os.unlink(name,dir_fd=root_fd)
                finally: os.close(root_fd)
    def verify(self,stage):
        root_fd=self._root_fd(); fd=None
        try:
            fd=os.open(stage.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root_fd)
            before=os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or fingerprint(before)!=stage.fingerprint:
                raise FetchError('staged_file_changed')
            digest=hashlib.sha256()
            while True:
                chunk=os.read(fd,65536)
                if not chunk: break
                digest.update(chunk)
            if digest.hexdigest()!=stage.sha256 or fingerprint(os.fstat(fd))!=stage.fingerprint:
                raise FetchError('staged_file_changed')
        except OSError as exc: raise FetchError('staged_file_changed') from exc
        finally:
            if fd is not None: os.close(fd)
            os.close(root_fd)
    def discard(self,stage):
        self.verify(stage)
        fd=self._root_fd()
        try: os.unlink(stage.name,dir_fd=fd)
        finally: os.close(fd)
