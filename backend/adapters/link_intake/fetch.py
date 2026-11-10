"""Bounded streaming into private staging, DNS checked and pinned at every hop.

Default transport bypasses environment proxies and urllib automatic redirects.
Injected DNS/transport ports are privileged host dependencies, never model JSON.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import codecs
import contextvars
import errno
import hashlib
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import socket
import ssl
import subprocess
import sys
import stat
import threading
import time
import uuid
from urllib.parse import urljoin
from .contracts import Candidate, ContractError, safe_url, instant, LINK_TTL_SECONDS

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
    response_media_type: str | None = None
    # Host-private routing evidence. Never copied into a receipt or MaterialRef.
    effective_url: str | None = field(default=None,repr=False)

_TOKEN = r"[!#$%&'*+.^_`|~0-9A-Za-z-]+"
_MEDIA_TYPE = re.compile(_TOKEN+r'/'+_TOKEN, re.ASCII)
_PARAMETER = re.compile(r'[ \t]*;[ \t]*('+_TOKEN+r')[ \t]*=[ \t]*('+_TOKEN+
                        r'|"(?:[\x20-\x21\x23-\x5b\x5d-\x7e]|\\[\x20-\x7e])*")[ \t]*', re.ASCII)
_HTML_START = re.compile(br'(?:<!doctype[ \t\r\n\f]+html(?=[ \t\r\n\f>])|'
                         br'<(?:html|head|body)(?=[ \t\r\n\f>/]))', re.I)

def _response_media_type(values):
    """Normalize the final HTTP field list without losing contradictory fields.

    Parameters are syntax checked, then discarded; no raw value is retained.
    Header evidence is never a substitute for verifying the staged bytes.
    """
    media_type=None; parameters={}; total=0
    for value in values:
        if type(value) is not str:
            raise FetchError('response_media_type_invalid')
        total+=len(value)
        if total>4096 or not value.isascii() or any(ord(c)<32 and c!='\t' for c in value) or '\x7f' in value:
            raise FetchError('response_media_type_invalid')
        value=value.strip(' \t')
        match=_MEDIA_TYPE.match(value)
        if match is None: raise FetchError('response_media_type_invalid')
        normalized=match[0].lower(); position=match.end()
        if media_type is not None and normalized!=media_type:
            raise FetchError('response_media_type_invalid')
        media_type=normalized
        while position<len(value):
            parameter=_PARAMETER.match(value,position)
            if parameter is None: raise FetchError('response_media_type_invalid')
            key,content=parameter.groups(); key=key.lower()
            if content.startswith('"'):
                content=re.sub(r'\\(.)',r'\1',content[1:-1])
            if key=='charset': content=content.lower()
            if key in parameters and parameters[key]!=content:
                raise FetchError('response_media_type_invalid')
            parameters[key]=content; position=parameter.end()
    return media_type


_request_cancel = contextvars.ContextVar('link_fetch_cancel',default=None)


def _dispatch_request(cancel_event,opener,/,*args,**kwargs):
    """Check after all hook/property/policy lookups, immediately before dispatch."""
    if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
    return opener(*args,**kwargs)


def _connect_numeric(target,*,timeout,cancel_event,deadline=None):
    """One nonblocking TCP attempt; numeric sockaddr never re-enters DNS."""
    address,port=target
    family=socket.AF_INET6 if ipaddress.ip_address(address).version==6 else socket.AF_INET
    sock=socket.socket(family,socket.SOCK_STREAM)
    deadline=time.monotonic()+timeout if deadline is None else deadline
    try:
        if cancel_event.is_set():raise FetchError('request_cancelled')
        if time.monotonic()>=deadline:raise TimeoutError('TCP deadline')
        sock.setblocking(False)
        code=sock.connect_ex((address,port))
        while code not in (0,errno.EISCONN):
            if code not in (errno.EINPROGRESS,errno.EWOULDBLOCK,errno.EALREADY,errno.EINTR):
                raise OSError(code,os.strerror(code))
            if cancel_event.is_set():raise FetchError('request_cancelled')
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('TCP deadline')
            _,writable,exceptional=select.select([], [sock], [sock], min(0.02,remaining))
            if writable or exceptional:code=sock.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR)
        if cancel_event.is_set():raise FetchError('request_cancelled')
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('TCP deadline')
        sock.settimeout(remaining)
        return sock
    except BaseException:
        sock.close();raise

class _SocketCancel:
    """Own and reap a cancellation watcher; never leave a detached I/O task."""
    def __init__(self,sock,event):
        self.stop=threading.Event()
        def watch():
            while not self.stop.wait(0.01):
                if event.is_set():
                    try:sock.shutdown(socket.SHUT_RDWR)
                    except OSError:pass
                    return
        self.thread=threading.Thread(target=watch,name='link-fetch-cancel',daemon=True)
        self.thread.start()
    def close(self):
        self.stop.set();self.thread.join()


def _stop_timer(timer):
    if timer is not None:
        timer.cancel();timer.join()


class _Response:
    def __init__(self,response,connection,*,socket=None,timer=None,cancellation=None):
        self.response=response; self.connection=connection
        self.socket=socket; self.timer=timer; self.cancellation=cancellation; self.deadline=None
        self.status=response.status
        try:
            headers=response.getheaders()
            self.header_fields=tuple(headers)  # host-private; preserve repeated Set-Cookie
            # Redirect/error representation metadata cannot replace final evidence
            # or mask an observed HTTP failure with a header parsing failure.
            self.response_media_type=(_response_media_type(v for k,v in headers if k.lower()=='content-type')
                                      if self.status==200 else None)
            self.headers={k.lower():v for k,v in headers}
        except Exception:
            self.close()
            raise
    def set_deadline(self,deadline): self.deadline=deadline
    def read(self,size):
        if self.deadline is not None:
            remaining=self.deadline-time.monotonic()
            if remaining<=0: raise FetchError('request_deadline')
            if self.socket is not None and not self.response.isclosed():self.socket.settimeout(remaining)
        # read(n) can wait for n bytes across indefinitely many short recv calls.
        # read1 returns available bytes after at most one buffered socket read.
        return self.response.read1(size)
    def close(self):
        _stop_timer(self.timer)
        if self.cancellation is not None:self.cancellation.close()
        try: self.response.close()
        finally: self.connection.close()

class PinnedHTTPTransport:
    def __init__(self,timeout=30): self.timeout=timeout
    def request_headers(self,url):
        """Trusted per-invocation host hook. Model/API inputs never supply headers."""
        return {}
    def _request_headers(self,url):
        extra=self.request_headers(url)
        if not isinstance(extra,dict) or len(extra)>32:raise FetchError('request_headers_invalid')
        forbidden=frozenset(('host','connection','content-length','transfer-encoding','te','trailer',
            'upgrade','keep-alive','proxy-authorization','proxy-connection','accept-encoding','content-type'))
        normalized=set();total=0
        for name,value in extra.items():
            if (type(name) is not str or re.fullmatch(_TOKEN,name,re.ASCII) is None
                    or name.lower() in forbidden or name.lower() in normalized
                    or type(value) is not str or not value.isascii() or len(value)>8192
                    or any(ord(c)<32 or ord(c)==127 for c in value)):
                raise FetchError('request_headers_invalid')
            normalized.add(name.lower());total+=len(name)+len(value)
        if total>16384:raise FetchError('request_headers_invalid')
        return dict(extra)
    def open(self,url,addresses,*,deadline=None,cancel_event=None):
        return self._open(url,addresses,deadline=deadline,cancel_event=cancel_event)
    def open_post(self,url,addresses,*,body,content_type,deadline=None,cancel_event=None):
        return self._open(url,addresses,deadline=deadline,body=body,content_type=content_type,cancel_event=cancel_event)
    def _open(self,url,addresses,*,deadline=None,body=None,content_type=None,cancel_event=None):
        if cancel_event is None:cancel_event=_request_cancel.get()
        if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
        parsed=safe_url(url,ephemeral=True)
        additional=self._request_headers(url)
        host=parsed.hostname.encode('idna').decode('ascii')
        port=parsed.port or (443 if parsed.scheme=='https' else 80)
        # Do not permit http.client to resolve the hostname a second time.
        if not addresses:raise FetchError('unsafe_address')
        dial_deadline=time.monotonic()+self.timeout
        if deadline is not None:dial_deadline=min(dial_deadline,deadline)
        timeout=dial_deadline-time.monotonic()
        if timeout<=0:raise FetchError('request_deadline')
        connection=http.client.HTTPConnection(host,port,timeout=timeout)
        sock=None;timer=None;cancellation=None
        try:
            for index,address in enumerate(addresses):
                if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
                timeout=dial_deadline-time.monotonic()
                if timeout<=0:raise FetchError('request_deadline')
                try:
                    sock=(_connect_numeric((address,port),timeout=timeout,cancel_event=cancel_event,deadline=dial_deadline)
                          if cancel_event is not None else socket.create_connection((address,port),timeout=timeout))
                except OSError as exc:
                    # Only pre-TLS route/family failures may use another IP
                    # from this already-validated DNS result. Never re-resolve
                    # or retry connection refusals/timeouts, TLS or HTTP here.
                    if (exc.errno not in (errno.ENETUNREACH,errno.EHOSTUNREACH,errno.EAFNOSUPPORT)
                            or index==len(addresses)-1):raise
                    continue
                break
            if parsed.scheme=='https':
                sock=ssl.create_default_context().wrap_socket(sock,server_hostname=host,do_handshake_on_connect=False)
            if deadline is not None:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise FetchError('request_deadline')
                # Also bound response-header trickles and blocked body I/O.
                pinned=sock
                def interrupt():
                    try:pinned.shutdown(socket.SHUT_RDWR)
                    except OSError:pass
                timer=threading.Timer(remaining,interrupt);timer.name='link-fetch-deadline';timer.daemon=True;timer.start()
                sock.settimeout(min(self.timeout,remaining))
            if cancel_event is not None:cancellation=_SocketCancel(sock,cancel_event)
            if parsed.scheme=='https':sock.do_handshake()
            connection.sock=sock
            target=parsed.path or '/'
            if parsed.query: target+='?'+parsed.query
            headers={'Accept-Encoding':'identity','Connection':'close'}
            if body is not None:headers['Content-Type']=content_type
            headers.update(additional)
            if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
            if deadline is not None and time.monotonic()>=deadline:raise FetchError('request_deadline')
            _dispatch_request(cancel_event,connection.request,
                'POST' if body is not None else 'GET',target,body=body,headers=headers)
            return _Response(connection.getresponse(),connection,socket=sock,timer=timer,cancellation=cancellation)
        except BaseException:
            _stop_timer(timer)
            if cancellation is not None:cancellation.close()
            connection.close()
            if sock is not None: sock.close()
            raise

_SYSTEM_RESOLVE = """import json,socket,sys
addresses=[]
for row in socket.getaddrinfo(sys.argv[1],int(sys.argv[2]),type=socket.SOCK_STREAM):
    value=row[4][0]
    if type(value) is not str or len(value)>128:
        raise ValueError('invalid DNS address')
    if value not in addresses:
        if len(addresses)>=64:
            raise ValueError('invalid DNS batch')
        addresses.append(value)
print(json.dumps(addresses))
"""


def system_resolver(host,port,*,deadline=None,cancel_event=None):
    """Isolate libc DNS in an exec child; every exit kills/reaps the child.

    Poll the same absolute deadline and cancellation event as the pinned fetch.
    No injected Python resolver runs in a forked host or detached thread.
    """
    def check():
        if cancel_event is not None and cancel_event.is_set():
            raise FetchError('request_cancelled')
        if deadline is not None and time.monotonic()>=deadline:
            raise FetchError('request_deadline')
    check()
    process=None
    try:
        process=subprocess.Popen([sys.executable,'-I','-S','-c',_SYSTEM_RESOLVE,host,str(port)],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            start_new_session=True)
    except OSError:
        pass
    if process is None:
        check()
        raise FetchError('unsafe_url_or_dns')
    try:
        while True:
            check()
            remaining=deadline-time.monotonic() if deadline is not None else 0.02
            try:raw,_=process.communicate(timeout=max(0,min(0.02,remaining)))
            except subprocess.TimeoutExpired:continue
            check()
            if process.returncode!=0:raise FetchError('unsafe_url_or_dns')
            try:
                values=json.loads(raw)
                if (type(values) is not list or len(values)>64
                        or any(type(v) is not str or len(v)>128 for v in values)):
                    raise ValueError()
                return tuple(values)
            except (ValueError,UnicodeError):pass
            raise FetchError('unsafe_url_or_dns')
    finally:
        # Kill the isolated group even if its leader already exited: a descendant
        # may still own stdout. All cleanup waits share a 100 ms ceiling.
        cleanup_deadline=time.monotonic()+0.1
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        try:process.communicate(timeout=max(0,cleanup_deadline-time.monotonic()))
        except subprocess.TimeoutExpired:
            process.stdout.close()
            try:process.wait(timeout=max(0,cleanup_deadline-time.monotonic()))
            except subprocess.TimeoutExpired:pass

def open_transport(transport,url,addresses,deadline=None,cancel_event=None):
    """Propagate host deadlines through explicitly supporting policy wrappers.

    Legacy injected transports retain their two-argument privileged port.
    Never bypass a custom transport's open method to invoke a native base.
    """
    if cancel_event is None:cancel_event=_request_cancel.get()
    if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
    token=_request_cancel.set(cancel_event)
    try:
        bounded=getattr(transport,'open_with_deadline',None)
        if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
        if deadline is not None and callable(bounded):
            return _dispatch_request(cancel_event,bounded,url,addresses,deadline=deadline)
        opener=transport.open
        if cancel_event is not None and cancel_event.is_set():raise FetchError('request_cancelled')
        if getattr(opener,'__func__',None) is PinnedHTTPTransport.open:
            return _dispatch_request(cancel_event,opener,url,addresses,deadline=deadline,cancel_event=cancel_event)
        return _dispatch_request(cancel_event,opener,url,addresses)
    finally:_request_cancel.reset(token)

class SecureFetcher:
    def __init__(self,staging_dir,*,resolver=system_resolver,transport=None,clock=None,
                 max_bytes=100*1024*1024,max_redirects=5,deadline=None,cancel_event=None,
                 fake_ip_range=None):
        self.root=Path(staging_dir)
        fd=private_root(self.root); self.root_identity=fingerprint(os.fstat(fd))[:2]; os.close(fd)
        if type(max_bytes) is not int or max_bytes<=0 or type(max_redirects) is not int or not 0<=max_redirects<=10:
            raise ValueError('fetch_limits_invalid')
        # Explicit host TUN policy only; never admit private networks generally.
        # A numeric input is never a TUN DNS answer.
        self.fake_ip_range = None
        if fake_ip_range is not None:
            try:
                network = ipaddress.ip_network(fake_ip_range, strict=True)
            except ValueError:
                raise ValueError('fake_ip_range_invalid') from None
            if not isinstance(network, ipaddress.IPv4Network) or not network.subnet_of(ipaddress.ip_network('198.18.0.0/15')):
                raise ValueError('fake_ip_range_invalid')
            self.fake_ip_range = network
        self.resolver=resolver; self.transport=transport or PinnedHTTPTransport()
        self.clock=clock or (lambda:datetime.now(timezone.utc))
        self.max_bytes=max_bytes; self.max_redirects=max_redirects
        if deadline is not None and (type(deadline) not in (int,float) or not math.isfinite(deadline)):
            raise ValueError('fetch_deadline_invalid')
        self.deadline=deadline
        self._cancel=cancel_event if cancel_event is not None else threading.Event()
        self._captures={}
        self._post_bindings={}

    def bind_capture(self,candidate,url,stage):
        """Bind one host-verified wire capture to an exact expiring candidate.

        No generated bytes, paths or model options enter this port. A provider
        may transfer its same-root inspection stage rather than download again.
        Once fetched, normal service ownership/UNKNOWN retention owns cleanup.
        """
        self._check_deadline()
        candidate.validate(); safe_url(url,ephemeral=True)
        if self.clock()>=instant(candidate.expires_at): raise FetchError('candidate_expired')
        self.verify_representation(stage,candidate.mime)
        if candidate.locator in self._captures: raise FetchError('capture_binding_exists')
        if len(self._captures)>=64: raise FetchError('capture_capacity')
        self._captures[candidate.locator]=(candidate,url,stage)

    def discard_captures(self):
        """Discard only still-unclaimed verified captures, never adopted stages."""
        for token,(_,_,stage) in tuple(self._captures.items()):
            try:self.discard(stage)
            except FetchError:continue
            del self._captures[token]
    @property
    def cancel_event(self):
        # Host/provider clones use this public port; keep one checked event.
        return self._cancel
    @cancel_event.setter
    def cancel_event(self,event):
        self._cancel=event if event is not None else threading.Event()
    def cancel(self):
        self._cancel.set()
    def _check_deadline(self):
        # Call only outside exception handlers, so no sensitive context attaches.
        if self._cancel.is_set():raise FetchError('request_cancelled')
        if self.deadline is not None and time.monotonic()>=self.deadline:
            raise FetchError('request_deadline')
    def _root_fd(self):
        fd=private_root(self.root)
        if fingerprint(os.fstat(fd))[:2]!=self.root_identity:
            os.close(fd); raise FetchError('staging_changed')
        return fd
    def _addresses(self,url):
        self._check_deadline()
        try:
            parsed=safe_url(url,ephemeral=True)
            host=parsed.hostname.encode('idna').decode('ascii')
            port=parsed.port or (443 if parsed.scheme=='https' else 80)
            numeric=False
            try: ipaddress.ip_address(host); numeric=True
            except ValueError:pass
            if numeric:
                addresses=(host,)
            else:
                self._check_deadline()
                if self.resolver is system_resolver:
                    addresses=system_resolver(host,port,deadline=self.deadline,cancel_event=self._cancel)
                else:
                    bounded=getattr(self.resolver,'resolve_with_deadline',None)
                    self._check_deadline()
                    if self.deadline is not None and callable(bounded):
                        addresses=tuple(bounded(host,port,deadline=self.deadline))
                    else:
                        # Legacy host ports retain their in-process two-arg ABI.
                        # Only default DNS / deadline-aware ports are strictly bounded.
                        addresses=tuple(self.resolver(host,port))
            self._check_deadline()
            if not addresses: raise FetchError('unsafe_address')
            for value in addresses:
                ip=ipaddress.ip_address(value)
                tun_answer = (not numeric and self.fake_ip_range is not None
                              and isinstance(ip, ipaddress.IPv4Address) and ip in self.fake_ip_range)
                if (not tun_answer and (not ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved)) or '%' in value:
                    raise FetchError('unsafe_address')
                if isinstance(ip,ipaddress.IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo):
                    raise FetchError('unsafe_address')
            return addresses
        except FetchError: raise
        except (ContractError,ValueError,OSError,UnicodeError):
            pass
        self._check_deadline()
        raise FetchError('unsafe_url_or_dns')
    def _validate_post(self,candidate,url,body):
        self._check_deadline()
        candidate.validate();safe_url(url,ephemeral=True)
        if not 0<(instant(candidate.expires_at)-self.clock()).total_seconds()<=LINK_TTL_SECONDS:
            raise FetchError('candidate_expired')
        if type(body) is not bytes or not 0<len(body)<=min(self.max_bytes,65536):
            raise FetchError('post_body_invalid')

    def bind_post(self,candidate,url,body):
        """Trusted exact candidate/form binding; no transform or response rewrite."""
        self._validate_post(candidate,url,body)
        old=self._post_bindings.get(candidate.locator)
        entry=(candidate,url,body)
        if old is not None and old!=entry:raise FetchError('post_binding_mismatch')
        if len(self._post_bindings)>=64 and old is None:raise FetchError('post_binding_capacity')
        self._post_bindings[candidate.locator]=entry

    def post(self,candidate,url,body):
        self._validate_post(candidate,url,body)
        return self._fetch(candidate,url,body=body)

    def _allowed_hosts(self,allowed_hosts):
        if allowed_hosts is None:return None
        if (type(allowed_hosts) not in (set,frozenset,list,tuple) or not 0<len(allowed_hosts)<=32
                or any(type(host) is not str or not host or len(host)>253
                       or any(c in host for c in '/:@?#') for host in allowed_hosts)):
            raise FetchError('allowed_hosts_invalid')
        try:return frozenset(host.rstrip('.').encode('idna').decode('ascii').lower() for host in allowed_hosts)
        except UnicodeError:pass
        raise FetchError('allowed_hosts_invalid')

    def _check_host(self,url,allowed_hosts):
        if allowed_hosts is None:return
        host=None
        try:host=safe_url(url,ephemeral=True).hostname.rstrip('.').encode('idna').decode('ascii').lower()
        except (ValueError,UnicodeError):pass
        if host not in allowed_hosts:raise FetchError('redirect_host_refused')

    def fetch(self,candidate,url,*,allowed_hosts=None):
        self._check_deadline()
        allowed_hosts=self._allowed_hosts(allowed_hosts)
        self._check_host(url,allowed_hosts)
        if not isinstance(candidate,Candidate): raise FetchError('candidate_required')
        if self.clock()>=instant(candidate.expires_at): raise FetchError('candidate_expired')
        entry=self._captures.get(candidate.locator)
        if entry is not None:
            if (candidate,url)!=entry[:2]: raise FetchError('capture_binding_mismatch')
            self._check_host(entry[2].effective_url or url,allowed_hosts)
            if entry[2].bytes>self.max_bytes:raise FetchError('size_limit')
            self.verify_representation(entry[2],candidate.mime)
            try:self._check_deadline()
            except FetchError:
                # The capture is still fetcher-owned; an aborted claim must
                # not leave its verified temporary file or binding behind.
                self.discard(entry[2])
                del self._captures[candidate.locator]
                raise
            del self._captures[candidate.locator]
            return entry[2]
        post=self._post_bindings.get(candidate.locator)
        if post is not None:
            if (candidate,url)!=post[:2]:raise FetchError('post_binding_mismatch')
            self._validate_post(candidate,url,post[2])
            return self._fetch(candidate,url,body=post[2],allowed_hosts=allowed_hosts)
        return self._fetch(candidate,url,allowed_hosts=allowed_hosts)

    def _fetch(self,candidate,url,*,body=None,allowed_hosts=None):
        self._check_deadline()
        if not isinstance(candidate,Candidate):raise FetchError('candidate_required')
        if self.clock()>=instant(candidate.expires_at):raise FetchError('candidate_expired')
        response=None; root_fd=None; name=None; completed=False; failure=None
        try:
            for hop in range(self.max_redirects+1):
                self._check_deadline()
                self._check_host(url,allowed_hosts)
                addresses=self._addresses(url)
                self._check_deadline()
                if body is None:
                    response=open_transport(self.transport,url,addresses,self.deadline,self._cancel)
                else:
                    open_post=getattr(self.transport,'open_post',None)
                    if not callable(open_post):
                        self._check_deadline()
                        raise FetchError('post_transport_required')
                    native_post=getattr(open_post,'__func__',None) is PinnedHTTPTransport.open_post
                    if (native_post
                            and (getattr(self.transport.open,'__func__',None) is not PinnedHTTPTransport.open
                                 or callable(getattr(self.transport,'open_with_deadline',None)))):
                        self._check_deadline()
                        raise FetchError('post_transport_required')
                    post_options={'deadline':self.deadline}
                    if native_post:
                        post_options['cancel_event']=self._cancel
                    token=_request_cancel.set(self._cancel)
                    try:
                        self._check_deadline()
                        response=_dispatch_request(self._cancel,open_post,url,addresses,body=body,
                            content_type='application/x-www-form-urlencoded;charset=UTF-8',**post_options)
                    finally:_request_cancel.reset(token)
                self._check_deadline()
                if isinstance(response,_Response):response.set_deadline(self.deadline)
                if response.status not in (301,302,303,307,308): break
                if body is not None:raise FetchError('post_redirect_refused')
                location=response.headers.get('location')
                response.close(); response=None
                if not isinstance(location,str) or not location: raise FetchError('redirect_invalid')
                if hop==self.max_redirects: raise FetchError('redirect_limit')
                next_url=urljoin(url,location)
                self._check_host(next_url,allowed_hosts)
                if safe_url(url,ephemeral=True).scheme=='https' and safe_url(next_url,ephemeral=True).scheme!='https':
                    # Refuse downgrade even if the redirect target is otherwise public.
                    self._addresses(next_url)
                    raise FetchError('redirect_downgrade')
                url=next_url
            if response.status!=200: raise FetchError('http_failed',http_status=response.status)
            if isinstance(response,_Response):
                response_media_type=response.response_media_type
            else:
                # Legacy trusted mapping transports have no duplicate field list.
                # Real transports must normalize the complete list as _Response does.
                response_media_type=_response_media_type(v for k,v in response.headers.items()
                                                         if type(k) is str and k.lower()=='content-type')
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
                    self._check_deadline()
                    chunk=response.read(min(65536,self.max_bytes-total+1))
                    self._check_deadline()
                    if not chunk: break
                    if not isinstance(chunk,bytes): raise FetchError('invalid_stream')
                    total+=len(chunk)
                    if total>self.max_bytes: raise FetchError('size_limit')
                    output.write(chunk); digest.update(chunk)
                if total==0 or (length is not None and total!=length): raise FetchError('length_mismatch')
                if self.clock()>=instant(candidate.expires_at): raise FetchError('candidate_expired')
                output.flush(); os.fsync(output.fileno()); info=os.fstat(output.fileno())
            os.fsync(root_fd)
            stage=VerifiedStage(name,digest.hexdigest(),total,fingerprint(info),self.clock().isoformat(),response_media_type,url)
            self._check_deadline()
            completed=True; return stage
        except FetchError: raise
        except Exception:
            # Freeze classification before cleanup can advance the clock or
            # cancellation state. Raise only after leaving this handler so the
            # lower-level exception cannot attach as sensitive context.
            failure='download_failed'
            if self._cancel.is_set():failure='request_cancelled'
            elif self.deadline is not None and time.monotonic()>=self.deadline:
                failure='request_deadline'
        finally:
            if response is not None: response.close()
            if root_fd is not None:
                try:
                    if name is not None and not completed: os.unlink(name,dir_fd=root_fd)
                finally: os.close(root_fd)
        raise FetchError(failure)
    def verify(self,stage):
        self._verify(stage)
    def verify_representation(self,stage,expected_mime):
        """Host-only staged integrity plus a conservative HTML byte predicate.

        This does not prove source identity, content completeness or permission.
        Binary signature/media-type policy remains exclusively with Core.
        """
        if (type(expected_mime) is not str or len(expected_mime)>4096
                or expected_mime!=expected_mime.lower() or _MEDIA_TYPE.fullmatch(expected_mime) is None):
            raise FetchError('representation_mismatch')
        if type(stage) is not VerifiedStage:
            raise FetchError('representation_mismatch')
        media_type=stage.response_media_type
        if media_type is not None and (type(media_type) is not str or len(media_type)>4096
                or _MEDIA_TYPE.fullmatch(media_type) is None or media_type!=media_type.lower()):
            raise FetchError('representation_mismatch')
        html=expected_mime=='text/html'
        if html and media_type not in (None,'text/html'):
            raise FetchError('representation_mismatch')
        self._verify(stage,html=html)
    def _verify(self,stage,*,html=False):
        if (type(stage.bytes) is not int or not 0<stage.bytes<=self.max_bytes
                or type(stage.name) is not str or re.fullmatch(r'stage-[a-f0-9]{32}',stage.name) is None
                or type(stage.sha256) is not str or re.fullmatch(r'[a-f0-9]{64}',stage.sha256) is None):
            raise FetchError('staged_file_changed')
        root_fd=self._root_fd(); fd=None; failure=None
        try:
            fd=os.open(stage.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=root_fd)
            before=os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or fingerprint(before)!=stage.fingerprint:
                raise FetchError('staged_file_changed')
            digest=hashlib.sha256(); total=0; head=b''
            decoder=codecs.getincrementaldecoder('utf-8-sig')('strict') if html else None
            while True:
                chunk=os.read(fd,65536)
                if not chunk: break
                total+=len(chunk)
                if total>self.max_bytes or total>stage.bytes: raise FetchError('staged_file_changed')
                if html:
                    if len(head)<4096: head+=chunk[:4096-len(head)]
                    text=decoder.decode(chunk)
                    if any(ord(c)<32 and c not in '\t\r\n\f' for c in text):
                        raise FetchError('representation_mismatch')
                digest.update(chunk)
            if total!=stage.bytes or digest.hexdigest()!=stage.sha256 or fingerprint(os.fstat(fd))!=stage.fingerprint:
                raise FetchError('staged_file_changed')
            current=os.stat(stage.name,dir_fd=root_fd,follow_symlinks=False)
            if fingerprint(current)!=stage.fingerprint: raise FetchError('staged_file_changed')
            if html:
                decoder.decode(b'',final=True)
                if head.startswith(b'\xef\xbb\xbf'): head=head[3:]
                if _HTML_START.match(head.lstrip(b' \t\r\n\f')) is None:
                    raise FetchError('representation_mismatch')
        except UnicodeError:
            failure='representation_mismatch'
        except OSError: failure='staged_file_changed'
        finally:
            if fd is not None: os.close(fd)
            os.close(root_fd)
        if failure is not None:raise FetchError(failure)
    def discard(self,stage):
        self.verify(stage)
        fd=self._root_fd(); failed=False
        try:
            if fingerprint(os.stat(stage.name,dir_fd=fd,follow_symlinks=False))!=stage.fingerprint:
                raise FetchError('staged_file_changed')
            os.unlink(stage.name,dir_fd=fd)
        except OSError:
            failed=True
        finally: os.close(fd)
        if failed:raise FetchError('staged_file_changed')
