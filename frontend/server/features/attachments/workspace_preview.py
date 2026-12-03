"""Safe read-only workspace/session file preview service under MGRS validation.

Enforces:
- Authenticated host identity (`request.auth['authenticated'] is True` & `principal`).
- Session authorization (`session_id in request.auth['allowed_sessions']`).
- Host-owned workspace root resolution (`app.services['workspace_roots']`), never browser paths.
- Lexical traversal rejection and descriptor-relative no-symlink file access.
- Zero-secret file blocklist (`.env*`, `*.pem`, `*.key`, SSH keys, credential files).
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import gzip
import hashlib
import io
import mimetypes
import os
from pathlib import Path
import re
import stat
import struct
import tarfile
from threading import Lock
import xml.etree.ElementTree as ET
import zipfile
import zlib

from server.app import Response
from server.shared.materials import MaterialAdapterError

DEFAULT_MAX_RAW_BYTES = 16 * 1024 * 1024  # 16 MiB (aligned with DSH excel.maxBytes)
DEFAULT_MAX_TEXT_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_LIST_ENTRIES = 500
MAX_ARCHIVE_TOC_ENTRIES = 500
MAX_ARCHIVE_ENTRIES = 4096
MAX_ARCHIVE_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_MEMBER_BYTES = 8 * 1024 * 1024
MAX_ARCHIVE_XML_BYTES = 2 * 1024 * 1024
MAX_PDF_TEXT_PAGES = 100
MAX_PDF_PAGE_CHARS = 20_000
_PDFIUM_LOCK = Lock()
_PATH_CONTROL = re.compile(r'[\x00-\x1f\x7f]')
_WINDOWS_DRIVE = re.compile(r'^[A-Za-z]:')
_ARCHIVE_MIMES = {
    'application/zip': 'zip',
    'application/x-zip-compressed': 'zip',
    'application/java-archive': 'zip',
    'application/x-tar': 'tar',
    'application/epub+zip': 'epub',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'pptx',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': 'xlsx',
}
_ARCHIVE_SUFFIXES = {
    '.tar.gz': 'tar', '.tgz': 'tar', '.tar': 'tar', '.zip': 'zip', '.jar': 'zip',
    '.epub': 'epub', '.docx': 'docx', '.pptx': 'pptx', '.xlsx': 'xlsx',
}
_INLINE_MIMES = frozenset({
    'application/pdf', 'image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/avif',
    'image/bmp', 'image/tiff', 'image/vnd.microsoft.icon', 'image/x-icon',
    'audio/aac', 'audio/flac', 'audio/mp4', 'audio/mpeg', 'audio/ogg', 'audio/opus',
    'audio/wav', 'audio/x-wav', 'audio/webm',
    'video/mp4', 'video/ogg', 'video/quicktime', 'video/webm', 'video/x-m4v', 'video/x-matroska',
    'font/woff', 'font/woff2', 'font/ttf', 'font/otf',
})
_RAW_CSP = "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"

_EXTRA_MIME_TYPES = {
    '.md': 'text/markdown',
    '.markdown': 'text/markdown',
    '.mdx': 'text/markdown',
    '.csv': 'text/csv',
    '.tsv': 'text/tab-separated-values',
    '.json': 'application/json',
    '.jsonl': 'application/jsonl',
    '.yaml': 'application/yaml',
    '.yml': 'application/yaml',
    '.toml': 'application/toml',
    '.ts': 'text/typescript',
    '.tsx': 'text/typescript',
    '.jsx': 'text/javascript',
    '.mjs': 'text/javascript',
    '.cjs': 'text/javascript',
    '.py': 'text/x-python',
    '.svg': 'image/svg+xml',
    '.webp': 'image/webp',
    '.avif': 'image/avif',
    '.woff': 'font/woff',
    '.woff2': 'font/woff2',
    '.ttf': 'font/ttf',
    '.otf': 'font/otf',
    '.epub': 'application/epub+zip',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.m4a': 'audio/mp4',
    '.wav': 'audio/wav',
    '.flac': 'audio/flac',
    '.opus': 'audio/opus',
    '.mkv': 'video/x-matroska',
}

_SENSITIVE_NAMES = frozenset({
    '.env', '.npmrc', '.netrc', '.git-credentials', '.pypirc',
    'id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa',
})
_SENSITIVE_SUFFIXES = ('.pem', '.key', '.p12', '.pfx', '.jks', '.keystore')


def _guess_mime(name: str) -> str:
    lower = name.lower()
    for ext, mime in _EXTRA_MIME_TYPES.items():
        if lower.endswith(ext):
            return mime
    guessed, _ = mimetypes.guess_type(name)
    return guessed or 'application/octet-stream'


def _is_sensitive_path(rel_parts: tuple[str, ...]) -> bool:
    for part in rel_parts:
        low = part.lower()
        if low in _SENSITIVE_NAMES or low.startswith('.env.'):
            return True
        if any(low.endswith(sfx) for sfx in _SENSITIVE_SUFFIXES):
            return True
    return False


def _require_auth_session(auth: dict | None, session_id: str | None) -> tuple[str, str | None, str]:
    if not isinstance(auth, dict) or auth.get('authenticated') is not True or not auth.get('principal'):
        raise MaterialAdapterError(401, 'authenticated_host_identity_required')
    if not isinstance(session_id, str) or not session_id.strip():
        raise MaterialAdapterError(400, 'session_id_required')
    sid = session_id.strip()
    allowed = auth.get('allowed_sessions', [])
    if not isinstance(allowed, list) or sid not in allowed:
        raise MaterialAdapterError(403, 'session_forbidden')
    return str(auth['principal']), auth.get('profile'), sid


def _resolve_workspace_root(app, auth: dict, session_id: str) -> Path:
    provider = app.services.get('workspace_roots')
    if provider is None:
        raise MaterialAdapterError(404, 'workspace_not_configured')
    raw_root = None
    if callable(provider):
        raw_root = provider(auth, session_id)
    elif isinstance(provider, dict):
        principal = auth.get('principal')
        profile = auth.get('profile')
        raw_root = (
            provider.get((principal, profile, session_id))
            or provider.get((principal, session_id))
            or provider.get(session_id)
        )
    if not raw_root:
        raise MaterialAdapterError(404, 'workspace_not_configured')
    return Path(os.path.abspath(raw_root))


def _workspace_parts(raw_rel: str | None, *, allow_root: bool = False) -> tuple[str, ...]:
    rel = raw_rel or ''
    if _PATH_CONTROL.search(rel) or '\\' in rel or rel.startswith('/') or _WINDOWS_DRIVE.match(rel):
        raise MaterialAdapterError(403, 'outside_workspace')
    if rel in ('', '.'):
        if allow_root:
            return ()
        raise MaterialAdapterError(400, 'path_required')
    parts = tuple(rel.split('/'))
    if any(part in ('', '.', '..') for part in parts):
        raise MaterialAdapterError(403, 'outside_workspace')
    if _is_sensitive_path(parts):
        raise MaterialAdapterError(403, 'sensitive_file_forbidden')
    return parts


def _open_component(parent_fd: int, name: str, *, directory: bool, root: bool) -> int:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if directory:
        flags |= os.O_DIRECTORY
    try:
        return os.open(name, flags, dir_fd=parent_fd)
    except OSError as exc:
        # Some kernels report ENOTDIR for O_DIRECTORY | O_NOFOLLOW on a link.
        if exc.errno == errno.ENOTDIR:
            try:
                is_link = stat.S_ISLNK(os.stat(name, dir_fd=parent_fd, follow_symlinks=False).st_mode)
            except OSError:
                is_link = False
            if is_link:
                raise MaterialAdapterError(403, 'symlink_escape_forbidden') from exc
        if exc.errno == errno.ELOOP:
            raise MaterialAdapterError(403, 'symlink_escape_forbidden') from exc
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            code = 'workspace_root_missing' if root else 'workspace-file/not-found'
            raise MaterialAdapterError(404, code) from exc
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise MaterialAdapterError(403, 'workspace-file/forbidden') from exc
        raise


@contextmanager
def _open_workspace(app, auth: dict, sid: str, parts: tuple[str, ...]):
    root = _resolve_workspace_root(app, auth, sid)
    fd = os.open(root.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        components = root.parts[1:] + parts
        for index, name in enumerate(components):
            in_root = index < len(root.parts) - 1
            child_fd = _open_component(fd, name, directory=in_root or index < len(components) - 1, root=in_root)
            os.close(fd)
            fd = child_fd
        yield fd, root.name, os.fstat(fd)
    finally:
        os.close(fd)


def _read_file(fd: int, info: os.stat_result, cap: int, *, sample: bool = False) -> bytes:
    if not stat.S_ISREG(info.st_mode):
        raise MaterialAdapterError(400, 'not-regular-file')
    if not sample and info.st_size > cap:
        raise MaterialAdapterError(413, 'too-large')
    with os.fdopen(fd, 'rb', closefd=False) as stream:
        data = stream.read(cap if sample else cap + 1)
    if not sample:
        if len(data) > cap:
            raise MaterialAdapterError(413, 'too-large')
        after = os.fstat(fd)
        if len(data) != info.st_size or (info.st_size, info.st_mtime_ns, info.st_ctime_ns) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns,
        ):
            raise MaterialAdapterError(409, 'workspace-file/changed')
    return data


def _file_version(info: os.stat_result, sha256_prefix: str = '') -> str:
    version = f'{info.st_mtime_ns}:{info.st_size}'
    return f'{version}:{sha256_prefix}' if sha256_prefix else version


def _is_binary_bytes(sample: bytes) -> bool:
    if b'\x00' in sample:
        # Allow UTF-16 BOM text files
        if sample.startswith((b'\xff\xfe', b'\xfe\xff')):
            return False
        return True
    return False


def _decode_text_bytes(data: bytes) -> str:
    if data.startswith(b'\xff\xfe'):
        return data[2:].decode('utf-16-le', errors='replace')
    if data.startswith(b'\xfe\xff'):
        return data[2:].decode('utf-16-be', errors='replace')
    return data.decode('utf-8', errors='replace')


def _safe_header_filename(name: str) -> str:
    cleaned = re.sub(r'[^A-Za-z0-9._-]', '_', name or 'file')
    return cleaned[:120] or 'file'


def handle_workspace_list(app, request) -> dict:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    parts = _workspace_parts(_single_query(request, 'path', required=False), allow_root=True)
    entries = []
    with _open_workspace(app, request.auth, sid, parts) as (fd, root_name, info):
        if not stat.S_ISDIR(info.st_mode):
            raise MaterialAdapterError(400, 'workspace-file/not-directory')
        with os.scandir(fd) as children:
            for child in children:
                try:
                    _workspace_parts(child.name)
                    child_info = child.stat(follow_symlinks=False)
                except (MaterialAdapterError, OSError):
                    continue
                directory = stat.S_ISDIR(child_info.st_mode)
                if not directory and not stat.S_ISREG(child_info.st_mode):
                    continue
                entries.append({
                    'name': child.name,
                    'type': 'directory' if directory else 'file',
                    'size': None if directory else child_info.st_size,
                    'mtime': child_info.st_mtime_ns,
                })
    entries.sort(key=lambda entry: (entry['type'] != 'directory', entry['name'].lower(), entry['name']))

    return {
        'session_id': sid,
        'path': '/'.join(parts),
        'root': root_name,
        'entries': entries[:MAX_LIST_ENTRIES],
        'truncated': len(entries) > MAX_LIST_ENTRIES,
    }


def handle_workspace_stat(app, request) -> dict:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    parts = _workspace_parts(_single_query(request, 'path'))
    name = parts[-1]
    with _open_workspace(app, request.auth, sid, parts) as (fd, _, st):
        if stat.S_ISDIR(st.st_mode):
            return {
                'session_id': sid,
                'path': '/'.join(parts),
                'name': name,
                'type': 'directory',
                'size': 0,
                'mtime_ns': st.st_mtime_ns,
                'version': str(st.st_mtime_ns),
                'mime': 'inode/directory',
                'binary': False,
            }
        sample = _read_file(fd, st, 4096, sample=True)
    mime = _guess_mime(name)
    binary = _is_binary_bytes(sample) or not (mime.startswith('text/') or mime in (
        'application/json', 'application/jsonl', 'application/yaml', 'application/toml',
        'application/javascript', 'image/svg+xml', 'application/xml',
    ))
    return {
        'session_id': sid,
        'path': '/'.join(parts),
        'name': name,
        'type': 'file',
        'size': st.st_size,
        'mtime_ns': st.st_mtime_ns,
        'version': _file_version(st),
        'mime': mime,
        'binary': binary,
    }


def handle_workspace_read(app, request) -> dict:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    parts = _workspace_parts(_single_query(request, 'path'))
    name = parts[-1]
    offset_raw = _single_query(request, 'offset', required=False) or '1'
    limit_raw = _single_query(request, 'limit', required=False) or '400'
    try:
        offset = max(1, int(offset_raw))
        limit = max(1, min(4000, int(limit_raw)))
    except ValueError as exc:
        raise MaterialAdapterError(400, 'invalid_range') from exc

    with _open_workspace(app, request.auth, sid, parts) as (fd, _, st):
        data = _read_file(fd, st, DEFAULT_MAX_TEXT_BYTES)
    if _is_binary_bytes(data[:4096]):
        raise MaterialAdapterError(415, 'not-text')

    sha_prefix = hashlib.sha256(data).hexdigest()[:12]
    all_lines = _decode_text_bytes(data).splitlines()
    start_idx = offset - 1
    selected = all_lines[start_idx:start_idx + limit]
    eof = (start_idx + len(selected)) >= len(all_lines)
    return {
        'session_id': sid,
        'path': '/'.join(parts),
        'name': name,
        'offset': offset,
        'lines': len(selected),
        'total_lines': len(all_lines),
        'text': '\n'.join(selected),
        'eof': eof,
        'version': _file_version(st, sha_prefix),
        'mime': _guess_mime(name),
    }


def handle_workspace_raw(app, request) -> Response:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    parts = _workspace_parts(_single_query(request, 'path'))
    name = parts[-1]
    download = _single_query(request, 'download', required=False)
    if download not in (None, '1'):
        raise MaterialAdapterError(400, 'invalid_download')
    with _open_workspace(app, request.auth, sid, parts) as (fd, _, st):
        data = _read_file(fd, st, DEFAULT_MAX_RAW_BYTES)
    mime = _guess_mime(name)
    if not download:
        inspect_preview_archive(data, name, mime)
    sha256_hex = hashlib.sha256(data).hexdigest()
    version = _file_version(st, sha256_hex[:12])
    safe_name = _safe_header_filename(name)
    disposition = 'inline' if not download and (mime in _INLINE_MIMES or mime == 'text/plain') else 'attachment'
    return Response(
        body=data,
        content_type=mime,
        status=200,
        headers={
            'X-Mimi-Resource-Version': version,
            'X-Mimi-Resource-SHA256': sha256_hex,
            'Content-Disposition': f'{disposition}; filename="{safe_name}"',
            'Content-Security-Policy': f'sandbox; {_RAW_CSP}' if disposition == 'attachment' else _RAW_CSP,
            'Referrer-Policy': 'no-referrer',
        },
    )


def handle_workspace_meta(app, request) -> dict:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    parts = _workspace_parts(_single_query(request, 'path'))
    name = parts[-1]
    with _open_workspace(app, request.auth, sid, parts) as (fd, _, st):
        data = _read_file(fd, st, DEFAULT_MAX_RAW_BYTES)
    sha256_hex = hashlib.sha256(data).hexdigest()
    version = _file_version(st, sha256_hex[:12])
    mime = _guess_mime(name)
    meta = {
        'session_id': sid,
        'path': '/'.join(parts),
        'name': name,
        'size': st.st_size,
        'version': version,
        'sha256': sha256_hex,
        'mime': mime,
    }

    if mime == 'application/pdf':
        return {**meta, **_inspect_pdf(data)}
    return {**meta, **inspect_preview_archive(data, name, mime, metadata=True)}


def _pdf_text_metadata(page_count, page_text):
    pages = []
    truncated = page_count > MAX_PDF_TEXT_PAGES
    for index in range(min(page_count, MAX_PDF_TEXT_PAGES)):
        text = page_text(index) or ''
        truncated |= len(text) > MAX_PDF_PAGE_CHARS
        pages.append(text[:MAX_PDF_PAGE_CHARS])
    return {'encrypted': False, 'pageCount': page_count, 'pages': pages, 'textTruncated': truncated}


def _inspect_pdf(data: bytes) -> dict:
    try:
        from pypdf import PdfReader
    except ImportError:
        PdfReader = None

    if PdfReader is not None:
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                return {'encrypted': True, 'pageCount': None, 'pages': []}
            return _pdf_text_metadata(len(reader.pages), lambda index: reader.pages[index].extract_text())
        except Exception:
            # Malformed document errors must not leak parser diagnostics to the client.
            pass

    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as pdfium_raw
    except ImportError:
        # The client can use its limited literal-stream scanner when neither reader is installed.
        return {'pdfError': 'parse_failed', 'pages': []} if PdfReader else {'pdfParser': 'unavailable'}

    try:
        # PDFium calls, including handle destruction, are serialized across HTTP threads.
        with _PDFIUM_LOCK, pdfium.PdfDocument(data) as document:
            if pdfium_raw.FPDF_GetSecurityHandlerRevision(document) >= 0:
                return {'encrypted': True, 'pageCount': None, 'pages': []}

            def page_text(index):
                page = document[index]
                try:
                    textpage = page.get_textpage()
                    try:
                        return textpage.get_text_bounded()
                    finally:
                        textpage.close()
                finally:
                    page.close()

            return _pdf_text_metadata(len(document), page_text)
    except pdfium.PdfiumError as exc:
        if exc.err_code == pdfium_raw.FPDF_ERR_PASSWORD:
            return {'encrypted': True, 'pageCount': None, 'pages': []}
        return {'pdfError': 'parse_failed', 'pages': []}


def _archive_kind(name: str, mime: str) -> str | None:
    lower = name.lower()
    for suffix, kind in _ARCHIVE_SUFFIXES.items():
        if lower.endswith(suffix):
            return kind
    return _ARCHIVE_MIMES.get(mime.lower().split(';', 1)[0].strip())


def _member_path(name: str) -> str:
    path = name.removesuffix('/')
    if _PATH_CONTROL.search(path) or '\\' in path or ':' in path or any(
        part in ('', '.', '..') for part in path.split('/')
    ):
        raise MaterialAdapterError(422, 'unsafe_archive_member')
    return path


def inspect_preview_archive(data: bytes, name: str, mime: str, *, metadata: bool = False) -> dict:
    kind = _archive_kind(name, mime)
    if kind is None:
        return {}
    if len(data) > DEFAULT_MAX_RAW_BYTES:
        raise MaterialAdapterError(413, 'archive_preview_limit')
    try:
        if kind == 'tar':
            return {'archiveEntries': _inspect_tar(data)}
        cd_offset, headers = _zip_directory(data)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = _validate_zip(archive, data, cd_offset, headers)
            if kind == 'zip':
                return {'archiveEntries': entries}
            if kind == 'epub':
                epub = _inspect_epub(archive)
                return {'epub': epub} if metadata else {}
            if kind == 'docx' and metadata:
                return {'paragraphs': _inspect_docx_paragraphs(archive)}
            return {}
    except (zipfile.BadZipFile, tarfile.TarError, OSError, EOFError, ET.ParseError, zlib.error, UnicodeError, RecursionError) as exc:
        raise MaterialAdapterError(422, 'invalid_preview_archive') from exc


def _zip_directory(data: bytes) -> tuple[int, list[tuple[int, int, int]]]:
    # Use the same classic, single-disk directory layout the DSH client reads.
    # Bound the actual record count before ZipFile allocates its member index.
    end = data.rfind(b'PK\x05\x06', max(0, len(data) - 65557), len(data) - 18)
    if end < 0:
        raise zipfile.BadZipFile('Missing end record')
    disk, directory_disk, disk_count, count, cd_size, cd_offset, comment_size = struct.unpack_from(
        '<4H2IH', data, end + 4,
    )
    if disk or directory_disk or disk_count != count or cd_offset + cd_size != end or end + 22 + comment_size != len(data):
        raise zipfile.BadZipFile('Unsupported directory layout')
    if count > MAX_ARCHIVE_ENTRIES:
        raise MaterialAdapterError(413, 'archive_preview_limit')
    headers = []
    central = cd_offset
    for _ in range(count):
        if central + 46 > end or data[central:central + 4] != b'PK\x01\x02':
            raise zipfile.BadZipFile('Invalid central header')
        compressed_size, file_size = struct.unpack_from('<2I', data, central + 20)
        name_size, extra_size, comment_size, member_disk = struct.unpack_from('<4H', data, central + 28)
        local_offset, = struct.unpack_from('<I', data, central + 42)
        central += 46 + name_size + extra_size + comment_size
        if member_disk:
            raise zipfile.BadZipFile('Unsupported central header')
        headers.append((compressed_size, file_size, local_offset))
    if central != end:
        raise zipfile.BadZipFile('Invalid central directory size')
    return cd_offset, headers


def _validate_zip(archive: zipfile.ZipFile, data: bytes, cd_offset: int, headers: list[tuple[int, int, int]]) -> list[dict]:
    members = archive.infolist()
    if len(members) != len(headers):
        raise zipfile.BadZipFile('Invalid directory count')
    entries = []
    ranges = []
    seen = set()
    expanded = 0
    for info, header in zip(members, headers):
        if header != (info.compress_size, info.file_size, info.header_offset):
            raise zipfile.BadZipFile('Unsupported central header')
        path = _member_path(info.orig_filename)
        file_type = stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0
        if path in seen or file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise MaterialAdapterError(422, 'unsafe_archive_member')
        seen.add(path)
        expanded += info.file_size
        if info.file_size > MAX_ARCHIVE_MEMBER_BYTES or expanded > MAX_ARCHIVE_EXPANDED_BYTES:
            raise MaterialAdapterError(413, 'archive_preview_limit')
        if info.file_size > 1024 * 1024 and info.file_size > 200 * info.compress_size:
            raise MaterialAdapterError(413, 'archive_preview_limit')
        ranges.append(_validate_zip_member(info, data, cd_offset))
        if len(entries) < MAX_ARCHIVE_TOC_ENTRIES:
            entries.append({
                'name': info.filename, 'directory': info.is_dir(),
                'uncompressedSize': info.file_size, 'compressedSize': info.compress_size,
            })
    ordered = sorted(ranges)
    if any(left[1] > right[0] for left, right in zip(ordered, ordered[1:])):
        raise zipfile.BadZipFile('Overlapping entries')
    return entries


def _validate_zip_member(info: zipfile.ZipInfo, data: bytes, cd_offset: int) -> tuple[int, int]:
    offset = info.header_offset
    if offset < 0 or offset + 30 > cd_offset or data[offset:offset + 4] != b'PK\x03\x04':
        raise zipfile.BadZipFile('Invalid local header')
    flags, method = struct.unpack_from('<2H', data, offset + 6)
    name_size, extra_size = struct.unpack_from('<2H', data, offset + 26)
    name_start = offset + 30
    start = name_start + name_size + extra_size
    end = start + info.compress_size
    if end > cd_offset or flags != info.flag_bits or flags & 1 or method != info.compress_type:
        raise zipfile.BadZipFile('Unsupported member')
    local_name = data[name_start:name_start + name_size].decode('utf-8' if flags & 0x800 else 'cp437')
    if local_name != info.orig_filename:
        raise zipfile.BadZipFile('Mismatched member name')

    compressed = memoryview(data)[start:end]
    if method == zipfile.ZIP_DEFLATED:
        # ZipExtFile stops at the claimed size. Check the actual deflate output
        # because the browser's DecompressionStream reads through to the end.
        stream = zlib.decompressobj(-zlib.MAX_WBITS)
        contents = stream.decompress(compressed, info.file_size + 1)
        if len(contents) > info.file_size:
            raise MaterialAdapterError(413, 'archive_preview_limit')
        if not stream.eof or stream.unused_data:
            raise zipfile.BadZipFile('Invalid deflate payload')
    elif method == zipfile.ZIP_STORED:
        contents = compressed
    else:
        raise zipfile.BadZipFile('Unsupported compression method')
    if len(contents) != info.file_size or zlib.crc32(contents) != info.CRC:
        raise zipfile.BadZipFile('Invalid member size or checksum')
    return offset, end


def _inspect_tar(data: bytes) -> list[dict]:
    if data.startswith(b'\x1f\x8b'):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            data = stream.read(MAX_ARCHIVE_EXPANDED_BYTES + 1)
    if len(data) > MAX_ARCHIVE_EXPANDED_BYTES:
        raise MaterialAdapterError(413, 'archive_preview_limit')
    entries = []
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as archive:
        for count, info in enumerate(archive, 1):
            if count > MAX_ARCHIVE_ENTRIES or info.size > MAX_ARCHIVE_MEMBER_BYTES:
                raise MaterialAdapterError(413, 'archive_preview_limit')
            # Standard tar tooling uses a leading ./ for a directory's contents.
            path = info.name.removeprefix('./')
            if info.isdir() and path == '.':
                continue
            path = _member_path(path)
            if path in seen or not (info.isfile() or info.isdir()) or info.sparse is not None:
                raise MaterialAdapterError(422, 'unsafe_archive_member')
            seen.add(path)
            if info.size < 0 or info.offset_data + info.size > len(data):
                raise tarfile.ReadError('Invalid member size')
            if len(entries) < MAX_ARCHIVE_TOC_ENTRIES:
                entries.append({
                    'name': info.name, 'directory': info.isdir(),
                    'uncompressedSize': info.size, 'compressedSize': info.size,
                })
    return entries


class _PreviewXMLBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise MaterialAdapterError(422, 'unsafe_archive_xml')


def _read_zip_xml(archive: zipfile.ZipFile, name: str) -> ET.Element:
    info = archive.getinfo(name)
    if info.file_size > MAX_ARCHIVE_XML_BYTES:
        raise MaterialAdapterError(413, 'archive_preview_limit')
    with archive.open(info) as stream:
        data = stream.read(MAX_ARCHIVE_XML_BYTES + 1)
    if len(data) > MAX_ARCHIVE_XML_BYTES:
        raise MaterialAdapterError(413, 'archive_preview_limit')
    return ET.fromstring(data, parser=ET.XMLParser(target=_PreviewXMLBuilder()))


def _inspect_epub(archive: zipfile.ZipFile) -> dict:
    names = archive.namelist()
    opf_path = None
    if 'META-INF/container.xml' in names:
        root = _read_zip_xml(archive, 'META-INF/container.xml')
        for elem in root.iter():
            if elem.tag.rsplit('}', 1)[-1] == 'rootfile' and elem.get('full-path'):
                opf_path = _member_path(elem.get('full-path'))
                break
    if not opf_path:
        opf_path = next((name for name in names if name.endswith('.opf')), None)
    result = {'title': None, 'creator': None, 'language': None, 'chapters': []}
    if opf_path not in names:
        return result
    root = _read_zip_xml(archive, opf_path)
    base_dir, _, _ = opf_path.rpartition('/')
    manifest = {}
    spine = []
    for elem in root.iter():
        tag = elem.tag.rsplit('}', 1)[-1].lower()
        if tag in ('title', 'creator', 'language') and elem.text and not result[tag]:
            result[tag] = elem.text.strip()
        elif tag == 'item' and elem.get('id') and elem.get('href'):
            href = elem.get('href').split('#', 1)[0]
            if href and not href.startswith('/') and ':' not in href:
                path = _member_path(f'{base_dir}/{href}' if base_dir else href)
                manifest[elem.get('id')] = path
        elif tag == 'itemref':
            spine.append(elem.get('idref'))
    result['chapters'] = [manifest[ref] for ref in spine if ref in manifest][:100]
    return result


def _inspect_docx_paragraphs(archive: zipfile.ZipFile) -> list[str]:
    name = 'word/document.xml'
    if name not in archive.namelist():
        return []
    root = _read_zip_xml(archive, name)
    paragraphs = []
    for elem in root.iter():
        if elem.tag.rsplit('}', 1)[-1] != 'p':
            continue
        line = ''.join(node.text for node in elem.iter() if node.tag.rsplit('}', 1)[-1] == 't' and node.text).strip()
        if line:
            paragraphs.append(line)
            if len(paragraphs) == 200:
                break
    return paragraphs


def _single_query(request, key: str, *, required: bool = True) -> str | None:
    values = request.query.get(key)
    if not values:
        if required:
            raise MaterialAdapterError(400, f'{key}_required')
        return None
    if len(values) != 1:
        raise MaterialAdapterError(400, 'ambiguous_material_query')
    return values[0]
