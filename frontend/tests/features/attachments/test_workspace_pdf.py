"""Exercise the authorized workspace metadata route with real PDF bytes."""

from io import BytesIO
from pathlib import Path
import struct
import sys
import zlib

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject, TextStringObject

FRONTEND = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(FRONTEND))

from server.app import App, Request
from server.features.attachments.feature import register


def dictionary(**fields):
    return DictionaryObject({NameObject('/' + key): value for key, value in fields.items()})


def name(value):
    return NameObject('/' + value)


def compressed_stream(data):
    stream = DecodedStreamObject()
    stream.set_data(data)
    return stream.flate_encode()


def make_pdf(*, password=None):
    """Two pages whose FlateDecode content uses CIDs mapped to Unicode by a CMap."""
    page_text = ['你好，世界', '第二页文献']
    chars = list(dict.fromkeys(''.join(page_text)))
    glyphs = {char: index for index, char in enumerate(chars, 1)}
    mappings = '\n'.join(f'<{glyph:04x}> <{ord(char):04x}>' for char, glyph in glyphs.items())
    cmap = (
        '/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n'
        '/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n'
        '/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n'
        '1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n'
        f'{len(glyphs)} beginbfchar\n{mappings}\nendbfchar\n'
        'endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend'
    )
    writer = PdfWriter()
    descendant = dictionary(
        Type=name('Font'), Subtype=name('CIDFontType0'), BaseFont=name('STSong-Light'),
        CIDSystemInfo=dictionary(Registry=TextStringObject('Adobe'), Ordering=TextStringObject('GB1'),
                                 Supplement=NumberObject(0)),
    )
    font = dictionary(
        Type=name('Font'), Subtype=name('Type0'), BaseFont=name('STSong-Light'),
        Encoding=name('Identity-H'), DescendantFonts=ArrayObject([descendant]),
        ToUnicode=writer._add_object(compressed_stream(cmap.encode('ascii'))),
    )
    font_ref = writer._add_object(font)
    for text in page_text:
        page = writer.add_blank_page(width=595, height=842)
        page[NameObject('/Resources')] = dictionary(Font=dictionary(F1=font_ref))
        encoded = ''.join(f'{glyphs[char]:04x}' for char in text)
        stream = f'BT /F1 18 Tf 40 760 Td <{encoded}> Tj ET'.encode('ascii')
        page[NameObject('/Contents')] = writer._add_object(compressed_stream(stream))
    if password is not None:
        writer.encrypt(password)
    output = BytesIO()
    writer.write(output)
    return output.getvalue(), page_text


def pack_first_page(document):
    """Put a page dictionary in an ObjStm and write its PDF 1.5 xref stream."""
    reader = PdfReader(BytesIO(document))
    page_id = reader.pages[0].indirect_reference.idnum
    offsets = reader.xref[0]
    start = offsets[page_id]
    end = document.index(b'endobj', start) + len(b'endobj')
    page_body = document[document.index(b'obj\n', start) + 4:end - len(b'endobj')]
    base = document[:start] + b' ' * (end - start) + document[end:document.rindex(b'\nxref') + 1]
    base = base.replace(b'%PDF-1.3', b'%PDF-1.5', 1)
    stream_id = max(offsets) + 1
    xref_id = stream_id + 1
    root = reader.trailer.raw_get('/Root').idnum

    def stream(obj_id, fields, payload):
        compressed = zlib.compress(payload)
        return (f'{obj_id} 0 obj\n<< {fields} /Filter /FlateDecode /Length {len(compressed)} >>\nstream\n'
                .encode('ascii') + compressed + b'\nendstream\nendobj\n')

    header = f'{page_id} 0 '.encode('ascii')
    objstm = stream(stream_id, f'/Type /ObjStm /N 1 /First {len(header)}', header + page_body)
    xref_offset = len(base) + len(objstm)
    xref = bytearray(struct.pack('>BIH', 0, 0, 65535))
    for obj_id in range(1, xref_id + 1):
        if obj_id == page_id:
            xref.extend(struct.pack('>BIH', 2, stream_id, 0))
        else:
            offset = {stream_id: len(base), xref_id: xref_offset}.get(obj_id, offsets.get(obj_id))
            xref.extend(struct.pack('>BIH', 1, offset, 0))
    return (base + objstm + stream(xref_id, f'/Type /XRef /W [1 4 2] /Size {xref_id + 1} /Root {root} 0 R', xref)
            + f'startxref\n{xref_offset}\n%%EOF\n'.encode('ascii'))


@pytest.fixture
def workspace(tmp_path):
    app = App(root=FRONTEND, services={'workspace_roots': {'session-pdf': tmp_path}})
    app.set_auth_provider(lambda _: dict(authenticated=True, principal='pdf-tester',
                                         profile='isolated', allowed_sessions=['session-pdf']))
    register(app)
    return app, tmp_path


def get_metadata(workspace, document):
    app, directory = workspace
    (directory / '中文.pdf').write_bytes(document)
    status, metadata = app.handle(Request('GET', '/api/features/attachments/workspace/meta',
                                          {'session_id': ['session-pdf'], 'path': ['中文.pdf']}, {}))
    assert status == 200
    return metadata


@pytest.mark.parametrize('objstm', [False, True])
def test_compressed_pdf_metadata_counts_pages_and_extracts_cjk(workspace, objstm):
    document, expected = make_pdf()
    if objstm:
        document = pack_first_page(document)
    reader = PdfReader(BytesIO(document))
    assert bool(reader.xref_objStm) is objstm
    assert all(page['/Contents']['/Filter'] == '/FlateDecode' for page in reader.pages)
    result = get_metadata(workspace, document)
    assert result['mime'] == 'application/pdf'
    assert result['pageCount'] == 2
    assert result['pages'] == expected
    assert result['encrypted'] is False


@pytest.mark.parametrize('password', ['locked', ''])
def test_encrypted_pdf_does_not_expose_text(workspace, password):
    document, _ = make_pdf(password=password)
    result = get_metadata(workspace, document)
    assert result['encrypted'] is True
    assert result['pageCount'] is None
    assert result['pages'] == []


def test_pdfium_reads_same_unicode_pages_without_pypdf(workspace, monkeypatch):
    document, expected = make_pdf()
    monkeypatch.setitem(sys.modules, 'pypdf', None)
    result = get_metadata(workspace, document)
    assert result['pageCount'] == 2
    assert result['pages'] == expected


def test_malformed_pdf_is_distinct_from_uninstalled_parsers(workspace, monkeypatch):
    malformed = b'%PDF-1.5\n(fake text) Tj\n%%EOF'
    assert get_metadata(workspace, malformed)['pdfError'] == 'parse_failed'
    monkeypatch.setitem(sys.modules, 'pypdf', None)
    monkeypatch.setitem(sys.modules, 'pypdfium2', None)
    assert get_metadata(workspace, malformed)['pdfParser'] == 'unavailable'
