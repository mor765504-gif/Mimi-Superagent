"""Offline intake. Only the authenticated host may resolve a blob to disk."""
from collections.abc import Mapping
from contextlib import contextmanager
import errno
import hashlib
import io
import ipaddress
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit
import zipfile
import zlib

from adapters.capability_contracts import CapabilityResult, MaterialRef

DEFAULT_MAX_FILE_BYTES = 100 * 1024 * 1024
_MIMES = {
    "pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "zip": "application/zip", "html": "text/html", "text": "text/plain",
    "png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif",
    "tiff": "image/tiff", "webp": "image/webp", "wav": "audio/wav",
    "mp3": "audio/mpeg", "flac": "audio/flac", "ogg": "application/ogg",
    "m4a": "audio/mp4", "aac": "audio/aac",
    "mp4": "video/mp4", "webm": "video/webm", "unknown": "application/octet-stream",
}
_EXTENSIONS = {".pdf": "pdf", ".docx": "docx", ".zip": "zip", ".html": "html",
               ".htm": "html", ".txt": "text", ".md": "text", ".markdown": "text",
               ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".gif": "gif",
               ".tif": "tiff", ".tiff": "tiff", ".webp": "webp", ".wav": "wav",
               ".mp3": "mp3", ".flac": "flac", ".ogg": "ogg", ".mp4": "mp4", ".webm": "webm", ".m4a":"m4a", ".aac":"aac"}


class _IntakeError(Exception):
    def __init__(self, gap, *, status="failed", data=None):
        self.gap, self.status, self.data = gap, status, data
        super().__init__(gap)


def _result(status, data=None, gaps=(), evidence_refs=()):
    return CapabilityResult(status, data, tuple(evidence_refs), tuple(dict.fromkeys(gaps)), (), None)


def _failure(exc):
    return _result(exc.status, exc.data, (exc.gap,))


def _host_value(host_ctx, name, default=None):
    return host_ctx.get(name, default) if isinstance(host_ctx, Mapping) else getattr(host_ctx, name, default)


def _limit(host_ctx, name, default):
    value = _host_value(host_ctx, name, default)
    if type(value) is not int or value < 1:
        raise _IntakeError("invalid_host_limits", status="unavailable")
    return value


def _safe_ref(value):
    # A reference is not a URL, an absolute path, or an OS traversal expression.
    # F0's blob: namespace is opaque; only the host maps it to a pathname.
    if isinstance(value, str) and value.startswith("blob:"):
        value = value[5:]
    return (isinstance(value, str) and bool(value) and not value.startswith("/")
            and not any(ord(char) < 32 for char in value) and "\\" not in value
            and ":" not in value and "%" not in value
            and all(part not in ("", ".", "..") for part in value.split("/")))


@contextmanager
def _open_controlled(path, root):
    """Open each component relative to a pinned root fd; never follow symlinks."""
    try:
        root = Path(root)
        path = Path(path)
        if not root.is_absolute() or not path.is_absolute() or ".." in root.parts or ".." in path.parts:
            raise _IntakeError("unsafe_blob_path")
        # The host's trusted root must itself be canonical, without symlinks.
        if root.resolve(strict=True) != root:
            raise _IntakeError("unsafe_blob_path")
        relative = path.relative_to(root)
        if not relative.parts:
            raise _IntakeError("unsafe_blob_path")
        directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in relative.parts[:-1]:
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd
            descriptor = os.open(relative.parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=directory_fd)
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise _IntakeError("unsafe_blob_path")
                stream = os.fdopen(descriptor, "rb")
            except BaseException:
                os.close(descriptor)
                raise
            with stream:
                yield stream, directory_fd, relative.parts[-1]
        finally:
            os.close(directory_fd)
    except (TypeError, ValueError):
        raise _IntakeError("unsafe_blob_path") from None
    except OSError as exc:
        gap = "unsafe_blob_path" if exc.errno in (errno.ELOOP, errno.ENOTDIR) else "blob_read_failed"
        raise _IntakeError(gap) from None


def _decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def _detect_type(data):
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "zip"
    signatures = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpeg"),
                  (b"GIF87a", "gif"), (b"GIF89a", "gif"), (b"II*\x00", "tiff"),
                  (b"MM\x00*", "tiff"), (b"fLaC", "flac"), (b"OggS", "ogg"),
                  (b"ID3", "mp3"), (b"\x1aE\xdf\xa3", "webm"))
    for signature, kind in signatures:
        if data.startswith(signature):
            return kind
    if data.startswith(b"RIFF") and len(data) >= 12:
        if data[8:12] == b"WAVE":
            return "wav"
        if data[8:12] == b"WEBP":
            return "webp"
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return "m4a" if data[8:12] in (b'M4A ',b'M4B ') else "mp4"
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    if not utf16 and len(data) >= 2 and data[0] == 0xff and data[1] & 0xe0 == 0xe0:
        return "aac" if data[1] & 0xf6 == 0xf0 else "mp3"
    sample = _decode_text(data[:65536])
    # Content markers, never MIME/name, decide whether this is HTML.
    if re.search(r"<(?:!doctype\s+html\b|html\b|head\b|body\b|p\b|table\b|div\b)", sample, re.I):
        return "html"
    if utf16:
        return "text"
    if b"\x00" not in data and not any(byte < 9 or 13 < byte < 32 for byte in data[:65536]):
        return "text"
    return "unknown"


def _check_zip(data, host_ctx, max_file_bytes):
    max_bytes = _limit(host_ctx, "max_archive_bytes", max_file_bytes)
    max_entries = _limit(host_ctx, "max_archive_entries", 10000)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > max_entries:
                raise _IntakeError("archive_too_many_entries")
            seen, total = set(), 0
            for entry in entries:
                name = entry.filename
                if (entry.orig_filename != name or "\\" in name or name.startswith("/")
                        or ":" in name or any(ord(char) < 32 for char in name)
                        or any(part in ("..", ".", "") for part in name.rstrip("/").split("/"))
                        or stat.S_ISLNK(entry.external_attr >> 16) or name in seen):
                    raise _IntakeError("unsafe_zip_entry")
                seen.add(name)
                total += entry.file_size
                if total > max_bytes:
                    raise _IntakeError("archive_too_large", data={"max_archive_bytes": max_bytes})
                if entry.flag_bits & 1:
                    raise _IntakeError("encrypted_zip_unsupported", status="unavailable")
            # Drain bounded chunks to validate real lengths and CRC, without extracting.
            actual_total = 0
            for entry in entries:
                if entry.is_dir():
                    continue
                with archive.open(entry) as member:
                    while True:
                        chunk = member.read(min(65536, max_bytes - actual_total + 1))
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        if actual_total > max_bytes:
                            raise _IntakeError("archive_too_large", data={"max_archive_bytes": max_bytes})
            return "docx" if {"[Content_Types].xml", "word/document.xml"} <= seen else "zip"
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, zlib.error):
        raise _IntakeError("invalid_zip") from None


def _type_gaps(material_ref, kind):
    declared = material_ref.mime.split(";", 1)[0].strip().lower()
    extension_kind = _EXTENSIONS.get(Path(material_ref.original_name or "").suffix.lower())
    accepted_mimes = {_MIMES[kind], "application/octet-stream"}
    if kind == "text":
        accepted_mimes.update(("text/markdown", "text/x-markdown"))
    if kind == "webm":
        accepted_mimes.add("audio/webm")
    if kind == "ogg":
        accepted_mimes.update(("audio/ogg", "video/ogg"))
    if kind in ('m4a','mp4'):
        accepted_mimes.update(('audio/mp4','audio/x-m4a','video/mp4'))
        if extension_kind in ('m4a','mp4'):
            extension_kind=kind
    mismatch = (extension_kind is not None and extension_kind != kind) or declared not in accepted_mimes
    if mismatch and kind == "html" and (extension_kind == "pdf" or declared == "application/pdf"):
        raise _IntakeError("media_type_mismatch", data={"media_type": "html", "mime": "text/html"})
    return ("media_type_mismatch",) if mismatch else ()


def _load_material(material_ref, *, host_ctx, _consume=None):
    if not isinstance(material_ref, MaterialRef):
        raise _IntakeError("material_ref_required")
    material_ref.validate()
    guard = _host_value(host_ctx, 'material_read_guard')
    def current():
        if guard is None:
            if _host_value(host_ctx, 'material_authority_required', False):
                raise _IntakeError('current_material_authority_required',status='needs_authorization')
            return
        from .production import MaterialAuthorityUnavailable
        try:
            if material_ref.to_dict() == guard.query['material']:
                guard.check(material_ref)
            else:
                from .job_store import ProcessingJobStore
                store = _host_value(host_ctx, 'processing_job_store')
                if type(store) is not ProcessingJobStore:
                    raise PermissionError('current_derived_authority_required')
                store.check_derived_read(material_ref, guard, action='resume')
        except PermissionError:
            raise _IntakeError('current_material_authority_required',status='needs_authorization') from None
        except MaterialAuthorityUnavailable:
            raise _IntakeError('current_material_authority_unavailable',status='unavailable') from None
    current()
    if not _safe_ref(material_ref.blob_ref):
        raise _IntakeError("unsafe_blob_ref")
    resolver = _host_value(host_ctx, "resolve_blob")
    root = _host_value(host_ctx, "blob_root")
    if not callable(resolver) or root is None:
        raise _IntakeError("host_blob_resolver_unavailable", status="unavailable")
    max_bytes = _limit(host_ctx, "max_file_bytes", DEFAULT_MAX_FILE_BYTES)
    try:
        # Full MaterialRef is passed so the host can check owner/source/revision/scope.
        if _host_value(host_ctx,'material_authority_required',False):
            from .production import MaterialRegistry
            registry=_host_value(host_ctx,'material_registry')
            if type(registry) is not MaterialRegistry:
                raise PermissionError('canonical_material_owner_required')
            path=registry.resolve_canonical(material_ref)
        else:path = resolver(material_ref)
    except PermissionError:
        raise _IntakeError("material_access_denied", status="needs_authorization") from None
    except Exception:
        status='unavailable' if _host_value(host_ctx,'material_authority_required',False) else 'failed'
        raise _IntakeError("blob_resolution_failed",status=status) from None
    with _open_controlled(path, root) as (stream, directory_fd, filename):
        before_stat = os.fstat(stream.fileno())
        if before_stat.st_size > max_bytes:
            raise _IntakeError("file_too_large", data={"max_file_bytes": max_bytes, "size_bytes": before_stat.st_size})
        if _host_value(host_ctx,'material_authority_required',False):
            from adapters.link_intake.host import read_mm_original
            from .production import MaterialAuthorityUnavailable
            def controlled_reader(exact):
                if exact!=material_ref:raise PermissionError('material_binding_changed')
                return stream.read(max_bytes+1)
            try:data=read_mm_original(material_ref,controlled_reader,host_ctx=host_ctx)
            except PermissionError:
                raise _IntakeError('current_material_authority_required',status='needs_authorization') from None
            except MaterialAuthorityUnavailable:
                raise _IntakeError('current_material_authority_unavailable',status='unavailable') from None
            except ValueError:
                raise _IntakeError('original_bytes_mismatch') from None
        else:data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise _IntakeError("file_too_large", data={"max_file_bytes": max_bytes})
        before_hash = hashlib.sha256(data).hexdigest()
        if before_hash != material_ref.sha256.lower():
            raise _IntakeError("sha256_mismatch")
        kind = _detect_type(data)
        if kind == "zip":
            kind = _check_zip(data, host_ctx, max_bytes)
        gaps = _type_gaps(material_ref, kind)
        consumed = _consume(data, kind) if _consume is not None else None
        # A second bounded read plus descriptor/path checks detects changes during inspection.
        stream.seek(0)
        digest, size = hashlib.sha256(), 0
        while True:
            chunk = stream.read(min(65536, max_bytes - size + 1))
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            if size > max_bytes:
                raise _IntakeError("original_changed")
        after_stat = os.fstat(stream.fileno())
        path_stat = os.stat(filename, dir_fd=directory_fd, follow_symlinks=False)
        identity = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        after_hash = digest.hexdigest()
        if before_hash != after_hash or identity(before_stat) != identity(after_stat) or identity(after_stat) != identity(path_stat):
            raise _IntakeError("original_changed")
        current()
    metadata = {"media_type": kind, "mime": _MIMES[kind], "size_bytes": len(data),
                "max_file_bytes": max_bytes, "sha256_before": before_hash, "sha256_after": after_hash}
    if _consume is not None:
        return data, metadata, gaps, consumed
    return data, metadata, gaps


def inspect_media(material_ref: MaterialRef, *, host_ctx) -> CapabilityResult:
    """Validate controlled bytes and report detected type, never fetch or modify."""
    try:
        _, metadata, gaps = _load_material(material_ref, host_ctx=host_ctx)
        if metadata["media_type"] == "unknown":
            return _result("unavailable", metadata, (*gaps, "unrecognized_media_type"))
        return _result("partial" if gaps else "ok", metadata, gaps)
    except _IntakeError as exc:
        return _failure(exc)


def is_safe_fetch_target(url: str) -> bool:
    """Pure lexical redirect guard; a future fetcher must ALSO validate resolved IPs.

    No DNS, sockets, requests or redirects occur here. A public-looking hostname
    can resolve privately; this function alone never authorizes a network fetch.
    """
    if not isinstance(url, str) or not url or any(ord(char) <= 32 or ord(char) == 127 for char in url) or "\\" in url:
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if parsed.scheme not in ("http", "https") or not host or parsed.username is not None or parsed.password is not None:
            return False
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            return False
        host = host.lower().rstrip(".")
        if "%" in host or host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
            return False
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            # Reject alternate IPv4 spellings used by some URL/IP stacks.
            if re.fullmatch(r"[0-9.]+", host) or re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host):
                return False
            return bool(re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", host))
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return address.is_global and not address.is_multicast and not address.is_reserved
    except ValueError:
        return False
