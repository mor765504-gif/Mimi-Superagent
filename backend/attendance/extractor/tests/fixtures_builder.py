"""Build DOCX fixtures that reproduce the MGW3681 attendance document layout.

The real Google-exported document (fetched 2026-09-13) maps headings to media
like this — note Week 7 is image5.png, NOT image7.png:
    Week 1 -> image4.png   Week 2 -> image7.png   Week 3 -> image6.png
    Week 4 -> image3.png   Week 5 -> image1.png   Week 6 -> image2.png
    Week 7 -> image5.png
"""
import io
import struct
import zipfile
import zlib

MGW3681_ORDER = {1: 'image4.png', 2: 'image7.png', 3: 'image6.png', 4: 'image3.png', 5: 'image1.png', 6: 'image2.png', 7: 'image5.png'}


def tiny_png(marker: int) -> bytes:
    """Valid 2x1 PNG whose pixel bytes encode `marker` (distinct sha per image)."""
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    raw = b'\x00' + bytes([marker % 256, (marker * 7) % 256, (marker * 13) % 256]) * 2
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def _para(text):
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _image_para(rel_id):
    return ('<w:p><w:r><w:drawing><wp:inline><a:graphic><a:graphicData><pic:pic><pic:blipFill>'
            f'<a:blip r:embed="{rel_id}"/></pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')


def build_docx(week_to_media: dict, *, preamble=('MGW3681 International Management', 'Attendance Codes S2 2026'),
               media_bytes: dict = None) -> bytes:
    """week_to_media: {week: media filename}; relationship ids are deliberately shuffled."""
    body = ''.join(_para(t) for t in preamble)
    rels = []
    weeks = sorted(week_to_media)
    for i, week in enumerate(weeks):
        rel_id = f'rId{100 - i}'  # descending ids: rel order != document order
        body += _para(f'Week {week}') + _image_para(rel_id)
        rels.append((rel_id, week_to_media[week]))
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
                f'<w:body>{body}</w:body></w:document>')
    rels_xml = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + ''.join(f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{name}"/>'
                          for rid, name in reversed(rels))
                + '<Relationship Id="rId7" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                  'Target="mailto:someone@example.edu" TargetMode="External"/></Relationships>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as zf:
        zf.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr('word/document.xml', document)
        zf.writestr('word/_rels/document.xml.rels', rels_xml)
        for week, name in week_to_media.items():
            zf.writestr(f'word/media/{name}', (media_bytes or {}).get(name) or tiny_png(week))
    return out.getvalue()
