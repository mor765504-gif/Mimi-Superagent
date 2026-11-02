"""Local-testable acquisition. This module has no network implementation.

Transport is a security boundary: it MUST connect only to pinned_ips (without
another DNS lookup), preserve the URL hostname for TLS verification/SNI and Host,
use no ambient proxy/auth/cookies, disable redirects and decompression, enforce
absolute monotonic deadline on connect/read/close, and report the actual peer IP.
A framed response MUST raise on incomplete HTTP framing, even without a length.
Resolver likewise MUST observe deadline and return all candidate numeric IPs.
Implementations that cannot provide these guarantees must not be used.
"""
from __future__ import annotations

from dataclasses import dataclass
from email.message import Message
import hashlib
import ipaddress
import math
import os
from pathlib import Path
import re
import time
from typing import Callable, Mapping, Protocol, Sequence
from urllib.parse import urljoin, urlsplit

from .safe_paths import create_private_file, open_private_directory, validate_filename


class DownloadError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)  # Never include signed URLs or transport error text.
        self.code = code
        self.status = 'needs_user' if code == 'resource_limit' else 'failed'


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    sha256: str
    bytes: int
    media_type: str


class Response(Protocol):
    status: int
    headers: Mapping[str, str]  # Must reject duplicate/conflicting framing headers.
    peer_ip: str

    def read(self, size: int, *, deadline: float) -> bytes:
        """Return at most size wire bytes; b'' means clean, framed EOF."""
        ...

    def close(self) -> None: ...


class Transport(Protocol):
    def open(self, url: str, *, pinned_ips: tuple[str, ...], deadline: float) -> Response: ...


class Resolver(Protocol):
    def __call__(self, host: str, port: int, *, deadline: float) -> Sequence[str]: ...


def _public_ip(value: str) -> str:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise DownloadError('unsafe_address') from None
    if (not address.is_global or address.is_multicast or address.is_unspecified
            or '%' in value or getattr(address, 'ipv4_mapped', None)
            or getattr(address, 'sixtofour', None) or getattr(address, 'teredo', None)):
        raise DownloadError('unsafe_address')
    if address.version == 6 and any(address in ipaddress.ip_network(prefix)
                                   for prefix in ('64:ff9b::/96', '64:ff9b:1::/48')):
        raise DownloadError('unsafe_address')
    return str(address)


def _target(url: str, resolver: Resolver, deadline: float) -> tuple[str, ...]:
    if not isinstance(url, str) or any(ord(c) <= 32 or ord(c) == 127 for c in url) or '\\' in url:
        raise DownloadError('unsafe_url')
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        if (parsed.scheme not in {'http', 'https'} or not host or parsed.username is not None
                or parsed.password is not None or '%' in parsed.netloc):
            raise DownloadError('unsafe_url')
        host = host.rstrip('.').lower()
        if ('.' not in host and ':' not in host) or host.endswith(('.localhost', '.local', '.internal', '.lan', '.home', '.test', '.invalid')) or host == 'localhost':
            raise DownloadError('unsafe_address')
        try:
            ipaddress.ip_address(host)
        except ValueError:
            addresses = resolver(host, port, deadline=deadline)
        else:
            addresses = [host]
        if not addresses:
            raise DownloadError('dns_unavailable')
        return tuple(dict.fromkeys(_public_ip(item) for item in addresses))
    except DownloadError:
        raise
    except (ValueError, UnicodeError):
        raise DownloadError('unsafe_url') from None


def download(url: str, *, transport: Transport, resolver: Resolver,
             temp_dir: str | Path, filename: str | None = None,
             max_bytes: int = 100 * 1024 * 1024, timeout: float = 120,
             cancelled: Callable[[], bool] = lambda: False) -> DownloadResult:
    """Acquire untrusted bytes; caller must verify, then ask Core to adopt.

    No adoption/delivery or hash deduplication occurs here. A successful return is
    only complete transfer evidence, not format, identity or completeness proof.
    Limits raise resource_limit; absent Content-Type remains octet-stream.
    """
    if (not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0
            or not math.isfinite(timeout) or timeout <= 0):
        raise DownloadError('invalid_limit')
    deadline = time.monotonic() + timeout
    response = None
    directory_fd = None
    name = None
    keep = False

    def check():
        if cancelled():
            raise DownloadError('cancelled')
        if time.monotonic() >= deadline:
            raise DownloadError('resource_limit')

    try:
        if filename is not None:
            validate_filename(filename)
        directory, directory_fd = open_private_directory(temp_dir)
        for hop in range(6):
            check()
            pins = _target(url, resolver, deadline)
            check()
            response = transport.open(url, pinned_ips=pins, deadline=deadline)
            check()
            if _public_ip(response.peer_ip) not in pins:
                raise DownloadError('peer_mismatch')
            headers = {}
            for key, value in response.headers.items():
                key = key.lower()
                if key in headers or not isinstance(value, str):
                    raise DownloadError('invalid_headers')
                headers[key] = value
            if response.status in {301, 302, 303, 307, 308}:
                location = headers.get('location')
                if not location or hop == 5:
                    raise DownloadError('redirect_limit' if hop == 5 else 'invalid_redirect')
                if any(ord(c) <= 32 or ord(c) == 127 for c in location) or '\\' in location:
                    raise DownloadError('invalid_redirect')
                response.close()
                response = None
                url = urljoin(url, location)
                continue
            if response.status != 200:
                raise DownloadError('http_status')
            break
        check()
        if headers.get('content-encoding', 'identity').lower() != 'identity':
            raise DownloadError('encoded_response')
        if 'transfer-encoding' in headers and 'content-length' in headers:
            raise DownloadError('invalid_headers')
        if headers.get('transfer-encoding', 'chunked').lower() != 'chunked':
            raise DownloadError('invalid_headers')
        length = headers.get('content-length')
        if length is not None:
            if not re.fullmatch(r'[0-9]+', length) or len(length) > 20:
                raise DownloadError('invalid_length')
            length = int(length)
            if length > max_bytes:
                raise DownloadError('resource_limit')
        disposition = headers.get('content-disposition')
        if disposition:
            message = Message()
            message['Content-Disposition'] = disposition
            remote_name = message.get_filename()
            if remote_name is not None:
                validate_filename(remote_name)
        # Also refuse traversal in a URL basename; do not use it as a path.
        basename = urlsplit(url).path.rsplit('/', 1)[-1]
        if basename:
            from urllib.parse import unquote
            validate_filename(unquote(basename))
        media_type = headers.get('content-type', 'application/octet-stream').split(';', 1)[0].strip().lower()
        if media_type not in {'application/pdf', 'application/epub+zip', 'application/octet-stream'}:
            raise DownloadError('unsupported_media_type')
        suffix = {'application/pdf': '.pdf', 'application/epub+zip': '.epub'}.get(media_type, '')
        name, descriptor = create_private_file(directory_fd, suffix)
        digest = hashlib.sha256()
        count = 0
        with os.fdopen(descriptor, 'wb') as stream:
            while True:
                check()
                read_size = min(65536, max_bytes - count + 1)
                chunk = response.read(read_size, deadline=deadline)
                check()
                if not isinstance(chunk, bytes) or len(chunk) > read_size:
                    raise DownloadError('invalid_stream')
                if not chunk:
                    break
                count += len(chunk)
                if count > max_bytes:
                    raise DownloadError('resource_limit')
                if length is not None and count > length:
                    raise DownloadError('length_mismatch')
                stream.write(chunk)
                digest.update(chunk)
            if count == 0 or (length is not None and count != length):
                raise DownloadError('truncated')
            stream.flush()
        response.close()
        response = None
        check()
        keep = True
        return DownloadResult(directory / name, digest.hexdigest(), count, media_type)
    except DownloadError:
        raise
    except TimeoutError:
        raise DownloadError('resource_limit') from None
    except Exception:
        raise DownloadError('acquisition_failed') from None
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass
        if directory_fd is not None:
            try:
                if name is not None and not keep:
                    os.unlink(name, dir_fd=directory_fd)
            finally:
                os.close(directory_fd)
