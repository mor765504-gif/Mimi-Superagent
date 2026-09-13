"""Bounded public-page GET, without proxies, cookies, auth or browser execution.

Input URLs must come from the caller's approved public source registry (normalized
ra_import.sources[].canonical_url). A fetched page is NOT a verified vacancy.
No registry enablement, opportunity classification, persistence or model calls.
"""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import http.client
import ipaddress
import queue
import re
import socket
import ssl
import threading
import time
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
import zlib

_DNS_SLOTS = threading.BoundedSemaphore(4)


class FetchError(Exception):
    pass


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise FetchError('timeout')
    return left


def _target(url):
    if not isinstance(url, str) or len(url) > 8192 or re.search(r'[\x00-\x20\x7f\\]', url):
        raise FetchError('invalid_url')
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or '@' in parsed.netloc:
            raise ValueError()
        host = parsed.hostname.encode('idna').decode('ascii').lower()
        if '%' in host or host.rstrip('.') in ('localhost', 'localhost.localdomain') or host.endswith('.localhost'):
            raise ValueError()
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        if not 1 <= port <= 65535:
            raise ValueError()
        if parsed.port == 0:
            raise ValueError()
    except (ValueError, UnicodeError):
        raise FetchError('invalid_url') from None
    authority = '[' + host + ']' if ':' in host else host
    if parsed.port is not None:
        authority += ':' + str(port)
    path = quote(parsed.path or '/', safe="/%:@!$&'()*+,;=-._~")
    query = quote(parsed.query, safe="/%?:@!$&'()*+,;=-._~")
    clean = urlunsplit((parsed.scheme, authority, path, query, ''))
    return clean, parsed.scheme, host, port, path + ('?' + query if query else ''), authority


def _public(ip):
    address = ipaddress.ip_address(ip)
    # Reject IPv4 transition/translation forms rather than route private IPv4
    # through an apparently global IPv6 endpoint.
    if address.version == 4 and any(address in ipaddress.ip_network(net) for net in
            ('192.0.0.0/24', '192.88.99.0/24', '198.18.0.0/15')):
        return False
    return address.is_global and not (address.is_multicast or address.is_reserved
        or (address.version == 6 and (address.ipv4_mapped or address.sixtofour or address.teredo
            or address in ipaddress.ip_network('64:ff9b::/96')
            or address in ipaddress.ip_network('64:ff9b:1::/48'))))


def _resolve(host, port, deadline):
    if not _DNS_SLOTS.acquire(timeout=_remaining(deadline)):
        raise FetchError('dns_capacity')
    result = queue.Queue(maxsize=1)
    def resolve():
        try:
            result.put(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError:
            result.put(None)
        finally:
            _DNS_SLOTS.release()
    threading.Thread(target=resolve, daemon=True).start()
    try:
        rows = result.get(timeout=_remaining(deadline))
    except queue.Empty:
        raise FetchError('timeout') from None
    if not rows:
        raise FetchError('dns_failed')
    if any(not _public(row[4][0]) for row in rows):
        raise FetchError('non_public_address')
    return rows[0]


class _Pinned(http.client.HTTPConnection):
    def __init__(self, host, port, address, secure, deadline):
        super().__init__(host, port, timeout=_remaining(deadline))
        self.address, self.secure, self.deadline = address, secure, deadline
        self.transport_socket = None
    def connect(self):
        family, kind, protocol, _, address = self.address
        self.sock = socket.socket(family, kind, protocol)
        self.transport_socket = self.sock
        self.sock.settimeout(_remaining(self.deadline))
        self.sock.connect(address)  # numeric sockaddr returned by validated DNS
        if self.secure:
            self.sock = ssl.create_default_context().wrap_socket(
                self.sock, server_hostname=self.host, do_handshake_on_connect=False)
            self.transport_socket = self.sock
            self.sock.do_handshake()


def _request(target, address, deadline, max_download, max_decoded):
    _, scheme, host, port, path, authority = target
    conn = _Pinned(host, port, address, scheme == 'https', deadline)
    def expire():
        if conn.transport_socket:
            try:
                conn.transport_socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()
    timer = threading.Timer(_remaining(deadline), expire)
    timer.daemon = True
    timer.start()
    response, headers = None, {}
    try:
        conn.request('GET', path, headers={'Host': authority, 'User-Agent': 'AssistHub-PublicSources/1.0',
                     'Accept': 'text/html, application/xhtml+xml, text/plain',
                     'Accept-Encoding': 'gzip, deflate', 'Connection': 'close'})
        response = conn.getresponse()
        headers = {k.lower(): v for k, v in response.getheaders()}
        if response.status in (301, 302, 303, 307, 308) or response.status != 200:
            return response.status, headers, b''
        encoding = headers.get('content-encoding', 'identity').lower().strip()
        if encoding not in ('identity', 'gzip', 'deflate'):
            raise FetchError('unsupported_content_encoding')
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == 'gzip' else zlib.MAX_WBITS) if encoding != 'identity' else None
        content, downloaded = bytearray(), 0
        while True:
            _remaining(deadline)
            chunk = response.read1(min(65536, max_download - downloaded + 1))
            if not chunk:
                break
            downloaded += len(chunk)
            if downloaded > max_download:
                raise FetchError('download_too_large')
            data = decoder.decompress(chunk, max_decoded - len(content) + 1) if decoder else chunk
            content.extend(data)
            if len(content) > max_decoded or (decoder and decoder.unconsumed_tail):
                raise FetchError('decoded_body_too_large')
        if response.length not in (None, 0):
            raise FetchError('incomplete_body')
        if decoder and (not decoder.eof or decoder.unused_data):
            raise FetchError('invalid_compressed_body')
        _remaining(deadline)
        return response.status, headers, bytes(content)
    except FetchError as exc:
        exc.http_status = response.status if response else None
        exc.headers = headers
        raise
    finally:
        timer.cancel()
        conn.close()


class _Visible(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.text, self.title = [], [], []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = (tag in ('script', 'style', 'noscript', 'template', 'head')
                  or 'hidden' in attrs or (attrs.get('aria-hidden') or '').lower() == 'true'
                  or re.search(r'(display\s*:\s*none|visibility\s*:\s*hidden)', attrs.get('style') or '', re.I))
        if tag not in ('area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'):
            self.stack.append((tag, bool(hidden)))
        if tag in ('p','div','br','li','h1','h2','h3','tr','section'):
            self.text.append('\n')
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)
    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        if tag in ('p','div','li','h1','h2','h3','tr','section'):
            self.text.append('\n')
    def handle_data(self, data):
        if any(tag == 'title' for tag, _ in self.stack):
            self.title.append(data)
        elif not any(hidden for _, hidden in self.stack):
            self.text.append(data)


def fetch_public_page(url, *, timeout=20, max_redirects=5,
                      max_download=2_000_000, max_decoded=4_000_000):
    """Return structured page result. Only caller-approved public URLs may be passed.

    status=fetched means transport/text extraction succeeded, never live-job
    verification. body is decoded bytes for immutable snapshot storage;
    content_hash hashes those exact bytes. Failure body/text/hash are null.
    HTTP errors retain http_status/headers, never imply vacancy closure.
    HTML extraction excludes explicit hidden elements, not external CSS/JS.
    No PDF parsing, pagination coverage, login solving or semantic classification.
    """
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 120
            or any(type(v) is not int or v <= 0 for v in (max_download, max_decoded))
            or type(max_redirects) is not int or not 0 <= max_redirects <= 10):
        raise ValueError('invalid_fetch_limits')
    out = {'status':'failed', 'error_code':None, 'requested_url':None, 'final_url':None,
           'http_status':None, 'content_type':None, 'content_hash':None, 'etag':None,
           'last_modified':None, 'title':None, 'text':None, 'body':None,
           'current_application_verified':False, 'started_at':datetime.now(timezone.utc).isoformat()}
    deadline, seen = time.monotonic() + timeout, set()
    try:
        target = _target(url)
        out['requested_url'] = target[0]
        for hop in range(max_redirects + 1):
            if target[0] in seen:
                raise FetchError('redirect_loop')
            seen.add(target[0])
            address = _resolve(target[2], target[3], deadline)
            out['final_url'] = target[0]
            status, headers, body = _request(target, address, deadline, max_download, max_decoded)
            out.update(http_status=status, content_type=headers.get('content-type'),
                       etag=headers.get('etag'), last_modified=headers.get('last-modified'))
            if status in (301, 302, 303, 307, 308):
                if hop == max_redirects:
                    raise FetchError('too_many_redirects')
                if not headers.get('location'):
                    raise FetchError('missing_redirect_location')
                target = _target(urljoin(target[0], headers['location']))
                continue
            if status != 200:
                raise FetchError('http_status')
            mime = headers.get('content-type', '').split(';')[0].strip().lower()
            if mime not in ('text/html', 'application/xhtml+xml', 'text/plain'):
                raise FetchError('unsupported_content_type')
            match = re.search(r'charset\s*=\s*["\']?([\w.-]+)', headers.get('content-type', ''), re.I)
            try:
                text = body.decode(match.group(1) if match else 'utf-8', errors='replace')
            except LookupError:
                raise FetchError('unsupported_charset') from None
            title = ''
            if mime != 'text/plain':
                parser = _Visible(); parser.feed(text); parser.close()
                text, title = ''.join(parser.text), ' '.join(''.join(parser.title).split())
            text = '\n'.join(' '.join(line.split()) for line in text.splitlines() if line.strip())
            if not text:
                raise FetchError('empty_body')
            out.update(status='fetched', title=title, text=text, body=body, content_hash=sha256(body).hexdigest())
            break
    except FetchError as exc:
        out['error_code'] = str(exc)
        if getattr(exc, 'http_status', None) is not None:
            out.update(http_status=exc.http_status, content_type=exc.headers.get('content-type'),
                       etag=exc.headers.get('etag'), last_modified=exc.headers.get('last-modified'))
    except (socket.timeout, TimeoutError):
        out['error_code'] = 'timeout'
    except ssl.SSLError:
        out['error_code'] = 'tls_failed'
    except (OSError, http.client.HTTPException):
        out['error_code'] = 'timeout' if time.monotonic() >= deadline else 'network_error'
    except zlib.error:
        out['error_code'] = 'invalid_compressed_body'
    out['finished_at'] = datetime.now(timezone.utc).isoformat()
    return out
