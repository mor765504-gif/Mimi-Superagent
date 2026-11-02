"""Bounded ZIP/EPUB verification without extraction or network access."""
from __future__ import annotations

import io
import posixpath
import stat
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
import zipfile

from .pdf_verify import _identity, _read_local, _result
from .safe_paths import validate_archive_path

MAX_ENTRIES = 2000
MAX_EXPANDED_BYTES = 512 * 1024 * 1024
MAX_ENTRY_BYTES = 64 * 1024 * 1024
MAX_XML_BYTES = 4 * 1024 * 1024
MAX_COMPRESSION_RATIO = 1000
CONTAINER = 'urn:oasis:names:tc:opendocument:xmlns:container'
OPF = 'http://www.idpf.org/2007/opf'
DC = 'http://purl.org/dc/elements/1.1/'
XHTML = 'http://www.w3.org/1999/xhtml'


def _xml(data):
    if (len(data) > MAX_XML_BYTES or b'\x00' in data
            or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper()):
        raise ValueError('unsafe_xml_or_limit')
    return ET.fromstring(data)


def _reference(base, href):
    parsed = urlsplit(href)
    if parsed.scheme or parsed.netloc or parsed.query or '\\' in href:
        raise ValueError('external_or_unsafe_reference')
    path = unquote(parsed.path)
    if not path or path.startswith('/'):
        raise ValueError('unsafe_reference')
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(base), path))
    return validate_archive_path(resolved)


def verify_epub(path, *, expected=None, source_access='unknown') -> dict:
    result = _result(source_access)
    try:
        data = _read_local(path)
    except (OSError, ValueError):
        result['evidence'].append({'check': 'local_file', 'status': 'unavailable_or_limit'})
        return result
    try:
        if not data.startswith(b'PK\x03\x04'):
            raise ValueError('zip_signature')
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_ENTRIES:
                raise ValueError('resource_limit')
            names, expanded = set(), 0
            for entry in entries:
                validate_archive_path(entry.filename)
                if entry.filename in names or entry.flag_bits & 1:
                    raise ValueError('duplicate_or_encrypted_entry')
                names.add(entry.filename)
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}):
                    raise ValueError('special_file')
                expanded += entry.file_size
                if (entry.file_size > MAX_ENTRY_BYTES or expanded > MAX_EXPANDED_BYTES
                        or entry.file_size > max(1, entry.compress_size) * MAX_COMPRESSION_RATIO):
                    raise ValueError('resource_limit')
            if (entries[0].filename != 'mimetype' or entries[0].compress_type != zipfile.ZIP_STORED
                    or archive.read('mimetype') != b'application/epub+zip'):
                raise ValueError('mimetype')
            # Stream all entries to validate CRC, actual expansion and framing;
            # no output paths are created. Metadata limits are checked separately.
            actual = 0
            for entry in entries:
                with archive.open(entry) as member:
                    count = 0
                    while True:
                        chunk = member.read(65536)
                        if not chunk:
                            break
                        count += len(chunk)
                        actual += len(chunk)
                        if count > MAX_ENTRY_BYTES or actual > MAX_EXPANDED_BYTES:
                            raise ValueError('resource_limit')
                    if count != entry.file_size:
                        raise ValueError('truncated_entry')

            def read_xml(name):
                if archive.getinfo(name).file_size > MAX_XML_BYTES:
                    raise ValueError('resource_limit')
                return _xml(archive.read(name))

            container = read_xml('META-INF/container.xml')
            if container.tag != '{' + CONTAINER + '}container':
                raise ValueError('container')
            roots = container.findall('./{' + CONTAINER + '}rootfiles/{' + CONTAINER + '}rootfile')
            if len(roots) != 1 or roots[0].get('media-type') != 'application/oebps-package+xml':
                raise ValueError('ambiguous_or_missing_rootfile')
            opf_path = validate_archive_path(roots[0].attrib['full-path'])
            package = read_xml(opf_path)
            if package.tag != '{' + OPF + '}package':
                raise ValueError('opf')
            manifest, hrefs = {}, set()
            for item in package.findall('./{' + OPF + '}manifest/{' + OPF + '}item'):
                ident = item.attrib['id']
                target = _reference(opf_path, item.attrib['href'])
                if not ident or ident in manifest or target in hrefs or target not in names:
                    raise ValueError('manifest_reference')
                manifest[ident] = (target, item.attrib['media-type'])
                hrefs.add(target)
            spine = package.find('{' + OPF + '}spine')
            if spine is None or not len(spine):
                raise ValueError('empty_spine')
            for item in spine:
                if item.tag != '{' + OPF + '}itemref' or item.get('idref') not in manifest:
                    raise ValueError('spine_reference')
                target, media = manifest[item.attrib['idref']]
                if media != 'application/xhtml+xml' or read_xml(target).tag != '{' + XHTML + '}html':
                    raise ValueError('spine_content')
            metadata = {}
            metadata_node = package.find('{' + OPF + '}metadata')
            if metadata_node is None:
                raise ValueError('missing_metadata')
            identifier_id = package.get('unique-identifier')
            identifiers = metadata_node.findall('{' + DC + '}identifier')
            if (not identifier_id or not any(node.get('id') == identifier_id and
                    (node.text or '').strip() for node in identifiers)
                    or package.get('version') not in {'2.0', '3.0'}):
                raise ValueError('missing_package_identifier')
            for required in ('title', 'language'):
                if not any((node.text or '').strip() for node in metadata_node.findall('{' + DC + '}' + required)):
                    raise ValueError('missing_required_metadata')
            for key, tag in [('title', 'title'), ('publisher', 'publisher'),
                             ('language', 'language'), ('year', 'date')]:
                values = [node.text.strip() for node in metadata_node.findall('{' + DC + '}' + tag)
                          if node.text and node.text.strip()]
                if len(values) == 1:
                    metadata[key] = values[0][:4096]
            roles = {}
            for node in metadata_node.findall('{' + OPF + '}meta'):
                if node.get('property') == 'role' and node.get('refines', '').startswith('#'):
                    roles.setdefault(node.get('refines')[1:], []).append((node.text or '').strip())
            authors, translators = [], []
            for node in metadata_node.findall('{' + DC + '}creator') + metadata_node.findall('{' + DC + '}contributor'):
                value = (node.text or '').strip()
                role = roles.get(node.get('id'), [node.get('{' + OPF + '}role', '')])
                if value and (role == ['aut'] or (role == [''] and node.tag == '{' + DC + '}creator')):
                    authors.append(value)
                elif value and role == ['trl']:
                    translators.append(value)
            for key, values in [('author', authors), ('translator', translators)]:
                if len(values) == 1:
                    metadata[key] = values[0][:4096]
            isbns = set()
            for node in identifiers:
                value = (node.text or '').strip()
                if node.get('{' + OPF + '}scheme', '').lower() == 'isbn' or value.lower().startswith('urn:isbn:'):
                    isbns.add(value)
            if len(isbns) == 1:
                metadata['isbn'] = isbns.pop()
            result['format_integrity'] = 'valid'
            result['evidence'].append({'check': 'epub_structure', 'status': 'valid',
                                       'entries': len(entries), 'spine_items': len(spine)})
            _identity(result, metadata, expected)
            result['evidence'].append({'check': 'completeness', 'source_access': source_access,
                                       'status': result['completeness_status']})
    except Exception as error:
        result['format_integrity'] = 'invalid'
        # Only locally generated reason codes, never private path/parser strings.
        reason = str(error) if type(error) is ValueError and str(error).replace('_', '').isalnum() else 'invalid_archive_or_xml'
        result['evidence'].append({'check': 'epub_structure', 'status': reason})
    return result
