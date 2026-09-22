"""Fetch linked attendance documents (Google Docs / Drive DOCX) as DOCX bytes."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

ALLOWED_HOSTS = {'docs.google.com', 'drive.google.com', 'drive.usercontent.google.com', 'doc-0s-docs.googleusercontent.com'}
MAX_BYTES = 40 * 1024 * 1024
DOCX_MAGIC = b'PK\x03\x04'


class DocumentUnreadable(Exception):
    pass


class _GoogleOnlyRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        host = urllib.parse.urlsplit(newurl).hostname or ''
        if not (host in ALLOWED_HOSTS or host.endswith('.googleusercontent.com')):
            raise DocumentUnreadable(f'redirect_to_unexpected_host:{host}')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def google_file_id(url: str) -> Optional[str]:
    m = re.search(r'/d/([A-Za-z0-9_-]{20,})', url) or re.search(r'[?&]id=([A-Za-z0-9_-]{20,})', url)
    return m.group(1) if m else None


def canonical_document_url(url: str) -> str:
    file_id = google_file_id(url)
    if not file_id:
        return url.split('#')[0]
    kind = 'document' if 'docs.google.com/document' in url else 'file'
    return f'https://docs.google.com/document/d/{file_id}' if kind == 'document' else f'https://drive.google.com/file/d/{file_id}'


def export_urls(url: str):
    file_id = google_file_id(url)
    if not file_id:
        return []
    urls = []
    if 'docs.google.com/document' in url:
        urls.append(f'https://docs.google.com/document/d/{file_id}/export?format=docx')
    urls.append(f'https://drive.google.com/uc?export=download&id={file_id}')
    return urls


def fetch_docx(url: str, timeout: int = 60, opener=None) -> bytes:
    candidates = export_urls(url)
    if not candidates:
        raise DocumentUnreadable('unsupported_document_url')
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _GoogleOnlyRedirect)
    errors = []
    for candidate in candidates:
        request = urllib.request.Request(candidate, headers={'User-Agent': 'AssistHub-attendance/1.0'})
        try:
            with opener.open(request, timeout=timeout) as response:
                data = response.read(MAX_BYTES + 1)
        except urllib.error.HTTPError as exc:
            errors.append(f'http_{exc.code}')
            continue
        except (urllib.error.URLError, OSError, DocumentUnreadable) as exc:
            errors.append(type(exc).__name__)
            continue
        if len(data) > MAX_BYTES:
            errors.append('too_large')
            continue
        if not data.startswith(DOCX_MAGIC):
            # Google returns an HTML sign-in page when the file is not shared.
            errors.append('not_docx_probably_access_denied')
            continue
        return data
    raise DocumentUnreadable(';'.join(errors) or 'unreadable')
