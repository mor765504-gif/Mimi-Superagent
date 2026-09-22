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
import zipfile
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


def map_docx(data: bytes) -> DocxWeekMap:
    if len(data) > MAX_DOCX_BYTES:
        raise DocxError('docx_too_large')
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        document = zf.read('word/document.xml')
        rels_xml = zf.read('word/_rels/document.xml.rels')
    except (zipfile.BadZipFile, KeyError) as exc:
        raise DocxError(f'invalid_docx:{type(exc).__name__}') from None

    rels = {}
    for rel in ET.fromstring(rels_xml).iter(f'{{{PKG_REL}}}Relationship'):
        if rel.get('TargetMode') == 'External':
            continue
        rels[rel.get('Id')] = posixpath.normpath(posixpath.join('word', rel.get('Target', '')))

    root = ET.fromstring(document)
    body = root.find(f'{{{W}}}body')
    if body is None:
        raise DocxError('docx_without_body')

    result = DocxWeekMap()
    current_week: Optional[int] = None
    current_heading: Optional[str] = None
    per_week_count: dict = {}
    position = 0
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
                blob = zf.read(target)
            except KeyError:
                continue
            ordinal = per_week_count.get(current_week, 0)
            per_week_count[current_week] = ordinal + 1
            result.images.append(WeekImage(current_week, current_heading, position, ordinal, rel_id, target, blob, _mime(target)))
            position += 1
    return result
