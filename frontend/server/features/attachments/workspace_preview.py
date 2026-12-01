"""Safe read-only workspace/session file preview service under MGRS validation.

Enforces:
- Authenticated host identity (`request.auth['authenticated'] is True` & `principal`).
- Session authorization (`session_id in request.auth['allowed_sessions']`).
- Host-owned workspace root resolution (`app.services['workspace_roots']`), never browser paths.
- Lexical traversal rejection + component-wise symlink-escape prevention.
- Zero-secret file blocklist (`.env*`, `*.pem`, `*.key`, SSH keys, credential files).
"""
from __future__ import annotations

import hashlib
import mimetypes
import os
from pathlib import Path
import re
import tarfile
import xml.etree.ElementTree as ET
import zipfile

from server.app import Response
from server.shared.materials import MaterialAdapterError

DEFAULT_MAX_RAW_BYTES = 16 * 1024 * 1024  # 16 MiB (aligned with DSH excel.maxBytes)
DEFAULT_MAX_TEXT_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_LIST_ENTRIES = 500
MAX_ARCHIVE_TOC_ENTRIES = 500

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
    '.flac': 'audio/flac',
    '.opus': 'audio/opus',
    '.mkv': 'video/x-matroska',
}

_SENSITIVE_NAMES = frozenset({
    '.env', '.npmrc', '.netrc', '.git-credentials', '.pypirc',
    'id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa',
})
_SENSITIVE_SUFFIXES = ('.pem', '.key', '.p12', '.pfx', '.jks', '.keystore')


def _guess_mime(path: Path) -> str:
    lower = path.name.lower()
    for ext, mime in _EXTRA_MIME_TYPES.items():
        if lower.endswith(ext):
            return mime
    guessed, _ = mimetypes.guess_type(path.name)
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
    root_path = Path(raw_root)
    if not root_path.is_dir():
        raise MaterialAdapterError(404, 'workspace_root_missing')
    return root_path.resolve(strict=True)


def _validate_and_resolve_path(root_real: Path, raw_rel: str | None, *, allow_root: bool = False) -> tuple[Path, tuple[str, ...]]:
    rel_text = '' if raw_rel is None else str(raw_rel)
    if '\0' in rel_text or re.search(r'[\x00-\x1f\x7f]', rel_text):
        raise MaterialAdapterError(403, 'outside_workspace')
    normalized = rel_text.replace('\\', '/').strip()
    if normalized in ('', '.'):
        if allow_root:
            return root_real, ()
        raise MaterialAdapterError(400, 'path_required')
    if normalized.startswith('/') or re.match(r'^[A-Za-z]:', normalized):
        raise MaterialAdapterError(403, 'outside_workspace')

    parts = tuple(seg for seg in normalized.split('/') if seg not in ('', '.'))
    if not parts:
        if allow_root:
            return root_real, ()
        raise MaterialAdapterError(400, 'path_required')
    if any(seg == '..' for seg in parts):
        raise MaterialAdapterError(403, 'outside_workspace')
    if _is_sensitive_path(parts):
        raise MaterialAdapterError(403, 'sensitive_file_forbidden')

    # Walk each component and enforce symlink-escape containment at every step.
    curr = root_real
    for seg in parts:
        curr = curr / seg
        if curr.is_symlink():
            resolved = curr.resolve(strict=False)
            if not resolved.is_relative_to(root_real):
                raise MaterialAdapterError(403, 'symlink_escape_forbidden')
    resolved_target = curr.resolve(strict=False)
    if not resolved_target.is_relative_to(root_real):
        raise MaterialAdapterError(403, 'symlink_escape_forbidden')
    if not curr.exists():
        raise MaterialAdapterError(404, 'workspace-file/not-found')
    return resolved_target, parts


def _file_version(target: Path, st: os.stat_result, sha256_prefix: str = '') -> str:
    return f'{st.st_mtime_ns}:{st.st_size}:{sha256_prefix}' if sha256_prefix else f'{st.st_mtime_ns}:{st.st_size}'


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
    root_real = _resolve_workspace_root(app, request.auth, sid)
    raw_path = _single_query(request, 'path', required=False) or ''
    target, parts = _validate_and_resolve_path(root_real, raw_path, allow_root=True)
    if not target.is_dir():
        raise MaterialAdapterError(400, 'workspace-file/not-directory')

    entries = []
    truncated = False
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if _is_sensitive_path((*parts, child.name)):
            continue
        if child.is_symlink():
            real_child = child.resolve(strict=False)
            if not real_child.is_relative_to(root_real):
                continue
        try:
            st = child.stat()
        except OSError:
            continue
        entries.append({
            'name': child.name,
            'type': 'directory' if child.is_dir() else 'file',
            'size': st.st_size if child.is_file() else None,
            'mtime': st.st_mtime_ns,
        })
        if len(entries) >= MAX_LIST_ENTRIES:
            truncated = True
            break

    return {
        'session_id': sid,
        'path': '/'.join(parts),
        'root': root_real.name,
        'entries': entries,
        'truncated': truncated,
    }


def handle_workspace_stat(app, request) -> dict:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    root_real = _resolve_workspace_root(app, request.auth, sid)
    raw_path = _single_query(request, 'path')
    target, parts = _validate_and_resolve_path(root_real, raw_path)
    st = target.stat()
    if target.is_dir():
        return {
            'session_id': sid,
            'path': '/'.join(parts),
            'name': target.name,
            'type': 'directory',
            'size': 0,
            'mtime_ns': st.st_mtime_ns,
            'version': str(st.st_mtime_ns),
            'mime': 'inode/directory',
            'binary': False,
        }
    if not target.is_file():
        raise MaterialAdapterError(400, 'not-regular-file')
    with target.open('rb') as fh:
        sample = fh.read(4096)
    mime = _guess_mime(target)
    binary = _is_binary_bytes(sample) or not (mime.startswith('text/') or mime in (
        'application/json', 'application/jsonl', 'application/yaml', 'application/toml',
        'application/javascript', 'image/svg+xml', 'application/xml',
    ))
    return {
        'session_id': sid,
        'path': '/'.join(parts),
        'name': target.name,
        'type': 'file',
        'size': st.st_size,
        'mtime_ns': st.st_mtime_ns,
        'version': _file_version(target, st),
        'mime': mime,
        'binary': binary,
    }


def handle_workspace_read(app, request) -> dict:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    root_real = _resolve_workspace_root(app, request.auth, sid)
    raw_path = _single_query(request, 'path')
    offset_raw = _single_query(request, 'offset', required=False) or '1'
    limit_raw = _single_query(request, 'limit', required=False) or '400'
    try:
        offset = max(1, int(offset_raw))
        limit = max(1, min(4000, int(limit_raw)))
    except ValueError as exc:
        raise MaterialAdapterError(400, 'invalid_range') from exc

    target, parts = _validate_and_resolve_path(root_real, raw_path)
    if not target.is_file():
        raise MaterialAdapterError(400, 'not-regular-file')
    st = target.stat()
    if st.st_size > DEFAULT_MAX_TEXT_BYTES:
        raise MaterialAdapterError(413, 'too-large')
    data = target.read_bytes()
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
        'name': target.name,
        'offset': offset,
        'lines': len(selected),
        'total_lines': len(all_lines),
        'text': '\n'.join(selected),
        'eof': eof,
        'version': _file_version(target, st, sha_prefix),
        'mime': _guess_mime(target),
    }


def handle_workspace_raw(app, request) -> Response:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    root_real = _resolve_workspace_root(app, request.auth, sid)
    raw_path = _single_query(request, 'path')
    target, _ = _validate_and_resolve_path(root_real, raw_path)
    if not target.is_file():
        raise MaterialAdapterError(400, 'not-regular-file')
    st = target.stat()
    if st.st_size > DEFAULT_MAX_RAW_BYTES:
        raise MaterialAdapterError(413, 'too-large')
    data = target.read_bytes()
    sha256_hex = hashlib.sha256(data).hexdigest()
    version = _file_version(target, st, sha256_hex[:12])
    mime = _guess_mime(target)
    safe_name = _safe_header_filename(target.name)
    return Response(
        body=data,
        content_type=mime,
        status=200,
        headers={
            'X-Mimi-Resource-Version': version,
            'X-Mimi-Resource-SHA256': sha256_hex,
            'Content-Disposition': f'inline; filename="{safe_name}"',
        },
    )


def handle_workspace_meta(app, request) -> dict:
    _, _, sid = _require_auth_session(request.auth, _single_query(request, 'session_id'))
    root_real = _resolve_workspace_root(app, request.auth, sid)
    raw_path = _single_query(request, 'path')
    target, parts = _validate_and_resolve_path(root_real, raw_path)
    if not target.is_file():
        raise MaterialAdapterError(400, 'not-regular-file')
    st = target.stat()
    if st.st_size > DEFAULT_MAX_RAW_BYTES:
        raise MaterialAdapterError(413, 'too-large')

    data = target.read_bytes()
    sha256_hex = hashlib.sha256(data).hexdigest()
    version = _file_version(target, st, sha256_hex[:12])
    mime = _guess_mime(target)
    lower = target.name.lower()
    meta = {
        'session_id': sid,
        'path': '/'.join(parts),
        'name': target.name,
        'size': st.st_size,
        'version': version,
        'sha256': sha256_hex,
        'mime': mime,
    }

    if lower.endswith(('.zip', '.jar')) and zipfile.is_zipfile(target):
        with zipfile.ZipFile(target, 'r') as zf:
            meta['archiveEntries'] = [
                {
                    'name': info.filename,
                    'directory': info.is_dir(),
                    'uncompressedSize': info.file_size,
                    'compressedSize': info.compress_size,
                }
                for info in zf.infolist()[:MAX_ARCHIVE_TOC_ENTRIES]
            ]
    elif lower.endswith(('.tar', '.tar.gz', '.tgz')):
        try:
            with tarfile.open(target, 'r:*') as tf:
                meta['archiveEntries'] = [
                    {
                        'name': m.name,
                        'directory': m.isdir(),
                        'uncompressedSize': m.size,
                        'compressedSize': m.size,
                    }
                    for m in tf.getmembers()[:MAX_ARCHIVE_TOC_ENTRIES]
                ]
        except tarfile.TarError:
            meta['archiveEntries'] = []
    elif lower.endswith('.epub') and zipfile.is_zipfile(target):
        meta['epub'] = _inspect_epub(target)
    elif lower.endswith('.docx') and zipfile.is_zipfile(target):
        meta['paragraphs'] = _inspect_docx_paragraphs(target)

    return meta


def _inspect_epub(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            names = set(zf.namelist())
            opf_path = None
            if 'META-INF/container.xml' in names:
                c_root = ET.fromstring(zf.read('META-INF/container.xml'))
                for elem in c_root.iter():
                    if elem.tag.endswith('rootfile') and elem.attrib.get('full-path'):
                        opf_path = elem.attrib['full-path']
                        break
            if not opf_path:
                opf_path = next((n for n in names if n.endswith('.opf')), None)
            if not opf_path or opf_path not in names:
                return {'title': None, 'creator': None, 'language': None, 'chapters': []}
            opf_root = ET.fromstring(zf.read(opf_path))
            title = creator = language = None
            manifest = {}
            chapters = []
            base_dir = opf_path.rsplit('/', 1)[0] + '/' if '/' in opf_path else ''
            for elem in opf_root.iter():
                tag = elem.tag.rsplit('}', 1)[-1].lower()
                if tag == 'title' and elem.text and not title:
                    title = elem.text.strip()
                elif tag == 'creator' and elem.text and not creator:
                    creator = elem.text.strip()
                elif tag == 'language' and elem.text and not language:
                    language = elem.text.strip()
                elif tag == 'item' and elem.attrib.get('id') and elem.attrib.get('href'):
                    manifest[elem.attrib['id']] = base_dir + elem.attrib['href']
                elif tag == 'itemref' and elem.attrib.get('idref') in manifest:
                    chapters.append(manifest[elem.attrib['idref']])
            return {'title': title, 'creator': creator, 'language': language, 'chapters': chapters[:100]}
    except Exception:
        return {'title': None, 'creator': None, 'language': None, 'chapters': []}


def _inspect_docx_paragraphs(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            if 'word/document.xml' not in zf.namelist():
                return []
            doc_root = ET.fromstring(zf.read('word/document.xml'))
            paragraphs = []
            for p_elem in doc_root.iter():
                if not p_elem.tag.endswith('}p') and p_elem.tag != 'p':
                    continue
                texts = [
                    t.text for t in p_elem.iter()
                    if (t.tag.endswith('}t') or t.tag == 't') and t.text
                ]
                line = ''.join(texts).strip()
                if line:
                    paragraphs.append(line)
                    if len(paragraphs) >= 200:
                        break
            return paragraphs
    except Exception:
        return []


def _single_query(request, key: str, *, required: bool = True) -> str | None:
    values = request.query.get(key)
    if not values:
        if required:
            raise MaterialAdapterError(400, f'{key}_required')
        return None
    if len(values) != 1:
        raise MaterialAdapterError(400, 'ambiguous_material_query')
    return values[0]
