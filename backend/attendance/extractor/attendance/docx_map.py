"""Map "Week N" headings to the images that follow them in a DOCX.

Embedded media filenames (image1.png, image7.png...) are NOT chronological:
Google Docs exports number media by upload/relationship order. The only
authoritative association is document order in word/document.xml, resolved
through word/_rels/document.xml.rels.
"""
from __future__ import annotations

import io
import posixpath
import re
import struct
import zipfile
import zlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Optional

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
V = 'urn:schemas-microsoft-com:vml'
PKG_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'

WEEK_HEADING = re.compile(r'^\s*wee[kl]\s*[-:#]?\s*(\d{1,2})\b', re.I)
MAX_DOCX_BYTES = 40 * 1024 * 1024
# Expanded budgets apply even to unused parts. Images can be referenced repeatedly,
# so their retained bytes and count need separate result budgets.
MAX_XML_BYTES = 16 * 1024 * 1024
MAX_ENTRY_BYTES = 40 * 1024 * 1024
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_IMAGE_BYTES = MAX_EXPANDED_BYTES
MAX_IMAGES = 4096


class DocxError(ValueError):
    pass


@dataclass
class WeekImage:
    week: Optional[int]
    heading: Optional[str]
    position: int            # ordinal of the image in document order (0-based)
    ordinal_in_week: int     # 0 for the first image under a heading
    rel_id: str
    media_path: str          # informational only; never used to infer week
    bytes: bytes
    mime: str


@dataclass
class DocxWeekMap:
    images: List[WeekImage] = field(default_factory=list)
    headings: List[int] = field(default_factory=list)

    def for_week(self, week: int) -> List[WeekImage]:
        return [img for img in self.images if img.week == week]


def _mime(path: str) -> str:
    ext = path.rsplit('.', 1)[-1].lower()
    return {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'gif': 'image/gif',
            'bmp': 'image/bmp', 'webp': 'image/webp', 'emf': 'image/emf', 'wmf': 'image/wmf'}.get(ext, 'application/octet-stream')


def _paragraph_text(p: ET.Element) -> str:
    return ''.join(t.text or '' for t in p.iter(f'{{{W}}}t')).strip()


class _DocxTreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        # Internal entities can expand beyond the archive's declared byte sizes.
        raise DocxError('invalid_docx:doctype')


def _xml(data: bytes) -> ET.Element:
    return ET.fromstring(data, parser=ET.XMLParser(target=_DocxTreeBuilder()))


def _check_directory(data: bytes) -> None:
    # Use the same bounded end-record reader as ZipFile, including ZIP64. It
    # reads at most the ZIP comment window and fixed-size records, no ZipInfo.
    end = zipfile._EndRecData(io.BytesIO(data))
    if end is None:
        raise zipfile.BadZipFile('Missing end record')
    if end[zipfile._ECD_DISK_NUMBER] or end[zipfile._ECD_DISK_START]:
        raise zipfile.BadZipFile('Multi-disk archive')
    if end[zipfile._ECD_ENTRIES_TOTAL] > MAX_ENTRIES:
        raise DocxError('docx_too_many_entries')
    directory_end = end[zipfile._ECD_LOCATION]
    if end[zipfile._ECD_SIGNATURE] == zipfile.stringEndArchive64:
        # Older Python end-record readers leave LOCATION pointing at the normal
        # EOCD, while newer readers adjust it to the ZIP64 EOCD itself.
        if data[directory_end:directory_end + 4] != zipfile.stringEndArchive64:
            directory_end -= zipfile.sizeEndCentDir64 + zipfile.sizeEndCentDir64Locator
    directory_size = end[zipfile._ECD_SIZE]
    offset = directory_end - directory_size
    if offset < 0 or directory_end > len(data):
        raise zipfile.BadZipFile('Bad central directory bounds')
    count = 0
    while offset < directory_end:
        # Fixed header only. Names, extra fields and comments stay in the input
        # buffer until all record framing and the actual count have been checked.
        if directory_end - offset < zipfile.sizeCentralDir:
            raise zipfile.BadZipFile('Truncated central directory')
        header = struct.unpack_from(zipfile.structCentralDir, data, offset)
        if header[zipfile._CD_SIGNATURE] != zipfile.stringCentralDir:
            raise zipfile.BadZipFile('Bad central directory signature')
        offset += (zipfile.sizeCentralDir + header[zipfile._CD_FILENAME_LENGTH]
                   + header[zipfile._CD_EXTRA_FIELD_LENGTH] + header[zipfile._CD_COMMENT_LENGTH])
        if offset > directory_end:
            raise zipfile.BadZipFile('Truncated central directory entry')
        count += 1
        if count > MAX_ENTRIES:
            raise DocxError('docx_too_many_entries')
    if count != end[zipfile._ECD_ENTRIES_TOTAL] or count != end[zipfile._ECD_ENTRIES_THIS_DISK]:
        raise zipfile.BadZipFile('Central directory count mismatch')


def _check_archive(zf: zipfile.ZipFile) -> None:
    entries = zf.infolist()
    if len(entries) > MAX_ENTRIES:
        raise DocxError('docx_too_many_entries')
    expanded = 0
    for entry in entries:
        if entry.filename.lower().endswith(('.xml', '.rels')) and entry.file_size > MAX_XML_BYTES:
            raise DocxError('docx_xml_too_large')
        if entry.file_size > MAX_ENTRY_BYTES:
            raise DocxError('docx_entry_too_large')
        expanded += entry.file_size
        if expanded > MAX_EXPANDED_BYTES:
            raise DocxError('docx_expanded_too_large')


def _read_entry(zf: zipfile.ZipFile, name: str, limit: int) -> bytes:
    # Bound the read as well as checking central-directory metadata beforehand.
    with zf.open(name) as source:
        data = source.read(limit + 1)
    if len(data) > limit:
        raise DocxError('docx_entry_too_large')
    return data


def map_docx(data: bytes) -> DocxWeekMap:
    if len(data) > MAX_DOCX_BYTES:
        raise DocxError('docx_too_large')
    try:
        _check_directory(data)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _check_archive(zf)
            return _map_archive(zf)
    except (zipfile.BadZipFile, LookupError, ET.ParseError, EOFError, OSError,
            UnicodeError, struct.error, RuntimeError, NotImplementedError, zlib.error) as exc:
        raise DocxError(f'invalid_docx:{type(exc).__name__}') from None


def _map_archive(zf: zipfile.ZipFile) -> DocxWeekMap:
    document = _read_entry(zf, 'word/document.xml', MAX_XML_BYTES)
    rels_xml = _read_entry(zf, 'word/_rels/document.xml.rels', MAX_XML_BYTES)

    rels = {}
    for rel in _xml(rels_xml).iter(f'{{{PKG_REL}}}Relationship'):
        if rel.get('TargetMode') == 'External':
            continue
        rels[rel.get('Id')] = posixpath.normpath(posixpath.join('word', rel.get('Target', '')))

    root = _xml(document)
    body = root.find(f'{{{W}}}body')
    if body is None:
        raise DocxError('docx_without_body')

    result = DocxWeekMap()
    current_week: Optional[int] = None
    current_heading: Optional[str] = None
    per_week_count: dict = {}
    position = 0
    image_bytes = 0
    for p in body.iter(f'{{{W}}}p'):  # document order, including table cells
        text = _paragraph_text(p)
        match = WEEK_HEADING.match(text) if text else None
        if match:
            current_week = int(match.group(1))
            current_heading = text[:200]
            result.headings.append(current_week)
        rel_ids = [b.get(f'{{{R}}}embed') for b in p.iter(f'{{{A}}}blip')]
        rel_ids += [v.get(f'{{{R}}}id') for v in p.iter(f'{{{V}}}imagedata')]
        for rel_id in rel_ids:
            target = rels.get(rel_id or '')
            if not target:
                continue
            try:
                entry = zf.getinfo(target)
                if position >= MAX_IMAGES:
                    raise DocxError('docx_too_many_images')
                remaining = MAX_IMAGE_BYTES - image_bytes
                if entry.file_size > remaining:
                    raise DocxError('docx_images_too_large')
                blob = _read_entry(zf, target, min(MAX_ENTRY_BYTES, remaining))
            except KeyError:
                continue
            image_bytes += len(blob)
            ordinal = per_week_count.get(current_week, 0)
            per_week_count[current_week] = ordinal + 1
            result.images.append(WeekImage(current_week, current_heading, position, ordinal, rel_id, target, blob, _mime(target)))
            position += 1
    return result
