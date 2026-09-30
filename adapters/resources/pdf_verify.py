"""Conservative PDF inspection. Valid format never proves a complete book."""
from __future__ import annotations

import importlib
import io
import os
from pathlib import Path
import re
import stat
import unicodedata
import zlib

MAX_FILE_BYTES = 100 * 1024 * 1024
MAX_PAGES = 10000
MAX_CONTENT_BYTES = 4 * 1024 * 1024
MAX_TOTAL_CONTENT_BYTES = 64 * 1024 * 1024
PDF_DEPENDENCY = 'pypdf==6.14.2'


def require_pdf_dependency():
    """P4 startup gate; ad-hoc verify_pdf continues to fail closed without it."""
    install = 'install adapters/ebook_acquire/requirements.txt in the MCP Python environment'
    try:
        parser = importlib.import_module('pypdf')
    except ImportError:
        raise RuntimeError('missing ' + PDF_DEPENDENCY + '; ' + install) from None
    if getattr(parser, '__version__', None) != PDF_DEPENDENCY.split('==')[1]:
        raise RuntimeError('requires ' + PDF_DEPENDENCY + '; ' + install)
    return parser


class _UnverifiedContent(Exception):
    """Unsupported decoding or resource exhaustion must not become valid."""


def _verify_page_contents(page, reader, parser, budget):
    contents = page.get('/Contents')
    if contents is None:
        return 0
    contents = contents.get_object()
    streams = contents if isinstance(contents, parser.generic.ArrayObject) else [contents]
    if len(streams) > 256:
        raise _UnverifiedContent('content_resource_limit')
    joined = bytearray()
    for reference in streams:
        stream = reference.get_object()  # Forces strict endstream/length parsing.
        if not isinstance(stream, parser.generic.StreamObject):
            raise ValueError('invalid_content_stream')
        filters = stream.get('/Filter')
        if isinstance(filters, parser.generic.ArrayObject):
            filters = list(filters)
            if len(filters) == 1:
                filters = filters[0]
        if stream.get('/DecodeParms') not in (None, parser.generic.NullObject()):
            raise _UnverifiedContent('unsupported_content_decode_parameters')
        # pypdf's Flate decoder can recover truncated zlib streams. Validate the
        # encoded payload independently with an output cap and required EOF.
        raw = stream._data
        limit = min(MAX_CONTENT_BYTES - len(joined), budget)
        if filters in ('/FlateDecode', '/Fl'):
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(raw, limit + 1)
            if len(decoded) > limit or decoder.unconsumed_tail:
                raise _UnverifiedContent('content_resource_limit')
            if not decoder.eof or decoder.unused_data:
                raise ValueError('truncated_or_trailing_flate_content')
        elif filters is None:
            decoded = raw
        else:
            raise _UnverifiedContent('unsupported_content_filter')
        if len(decoded) > limit:
            raise _UnverifiedContent('content_resource_limit')
        joined.extend(decoded)
        joined.extend(b'\n')
        budget -= len(decoded) + 1
        if budget < 0 or len(joined) > MAX_CONTENT_BYTES:
            raise _UnverifiedContent('content_resource_limit')
    decoded_stream = parser.generic.DecodedStreamObject()
    decoded_stream.set_data(bytes(joined))
    # Force lazy operator parsing too (e.g. unterminated strings/inline images).
    content = parser.generic.ContentStream(decoded_stream, reader)
    _ = content.operations
    return len(joined)


def _result(source_access='unknown'):
    return {'format_integrity': 'unknown', 'identity_status': 'uncertain',
            'completeness_status': 'partial' if source_access == 'preview' else 'unknown',
            'evidence': [], 'metadata': {}}


def _read_local(path, limit=MAX_FILE_BYTES):
    # Caller supplies a trusted local handle, never a model-controlled path.
    descriptor = os.open(Path(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('not_regular_file')
        if info.st_size > limit:
            raise ValueError('resource_limit')
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError('resource_limit')
        return data


def _normalize(value, key):
    value = unicodedata.normalize('NFKC', str(value)).casefold().strip()
    if key == 'isbn':
        return re.sub(r'[^0-9x]', '', value.removeprefix('urn:isbn:'))
    return ' '.join(value.split())


def _valid_isbn(value):
    value = _normalize(value, 'isbn')
    if re.fullmatch(r'[0-9]{9}[0-9x]', value):
        digits = [10 if c == 'x' else int(c) for c in value]
        return sum((10 - i) * digit for i, digit in enumerate(digits)) % 11 == 0
    if re.fullmatch(r'97[89][0-9]{10}', value):
        return sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(value)) % 10 == 0
    return False


def _identity(result, metadata, expected):
    """Compare only explicit expected fields. Metadata is evidence, not authority.

    Supported expected keys: title, author, isbn, publisher, year, translator,
    language. A title alone is insufficient. Missing/unsupported fields leave
    uncertainty; any observed conflict prevents a match.
    """
    result['metadata'] = metadata
    if not expected or not isinstance(expected, dict):
        return
    keys = ('title', 'author', 'isbn', 'publisher', 'year', 'translator', 'language')
    compared, missing, conflicts = [], [], []
    for key, wanted in expected.items():
        if wanted is None or wanted == '':
            continue
        actual = metadata.get(key)
        if key not in keys or not actual or (key == 'isbn' and
                (not _valid_isbn(wanted) or not _valid_isbn(actual))):
            missing.append(key)
        elif _normalize(wanted, key) == _normalize(actual, key):
            compared.append(key)
        else:
            conflicts.append(key)
    if conflicts:
        result['identity_status'] = 'mismatch'
    elif not missing and ('isbn' in compared or {'title', 'author'} <= set(compared)):
        result['identity_status'] = 'matched'
    result['evidence'].append({'check': 'metadata_comparison', 'matched_fields': compared,
                               'missing_fields': missing, 'conflicting_fields': conflicts,
                               'basis': 'embedded_metadata_not_independent_authentication'})


def verify_pdf(path, *, expected=None, source_access='unknown') -> dict:
    result = _result(source_access)
    try:
        data = _read_local(path)
    except (OSError, ValueError):
        result['evidence'].append({'check': 'local_file', 'status': 'unavailable_or_limit'})
        return result
    if not re.match(rb'%PDF-\d\.\d(?:\r|\n)', data) or not data.rstrip().endswith(b'%%EOF'):
        result['format_integrity'] = 'invalid'
        result['evidence'].append({'check': 'signature_eof', 'status': 'invalid'})
        return result
    try:
        parser = importlib.import_module('pypdf')
    except ImportError:
        result['evidence'].append({'check': 'parser', 'status': 'unavailable'})
        return result  # Fail closed: never format_integrity=valid without a parser.
    try:
        reader = parser.PdfReader(io.BytesIO(data), strict=True)
        if reader.is_encrypted:
            result['evidence'].append({'check': 'encryption', 'status': 'requires_user'})
            return result
        pages = len(reader.pages)
        if not 0 < pages <= MAX_PAGES:
            raise ValueError('page_limit_or_empty')
        # Resolve every page and its content streams under explicit decode caps.
        content_bytes = 0
        for page in reader.pages:
            if page.get('/Type') != '/Page' or len(page.mediabox) != 4:
                raise ValueError('invalid_page')
            content_bytes += _verify_page_contents(page, reader, parser,
                                                    MAX_TOTAL_CONTENT_BYTES - content_bytes)
        metadata = reader.metadata or {}
        fields = {'title': '/Title', 'author': '/Author', 'isbn': '/ISBN',
                  'publisher': '/Publisher', 'year': '/Year', 'translator': '/Translator',
                  'language': '/Language'}
        observed = {key: str(metadata[pdf_key])[:4096] for key, pdf_key in fields.items()
                    if metadata.get(pdf_key)}
        result['format_integrity'] = 'valid'
        result['evidence'].append({'check': 'pypdf_strict', 'status': 'valid', 'pages': pages,
                                   'decoded_content_bytes': content_bytes,
                                   'scope': 'page_tree_and_content_streams_not_visual_rendering'})
        _identity(result, observed, expected)
        result['evidence'].append({'check': 'completeness', 'source_access': source_access,
                                   'status': result['completeness_status']})
    except _UnverifiedContent as error:
        result['evidence'].append({'check': 'content_streams', 'status': str(error)})
    except Exception:
        result['format_integrity'] = 'invalid'
        result['evidence'].append({'check': 'pypdf_strict', 'status': 'parser_error'})
    return result
