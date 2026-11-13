"""AP7-F05 regression fixtures are generated locally, never fetched."""
import io
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from attendance import docx_map, documents
from attendance.docx_map import DocxError, map_docx
from attendance.documents import DocumentUnreadable, fetch_docx
from fixtures_builder import build_docx


def archive(parts):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, content in parts:
            zf.writestr(name, content)
    return output.getvalue()


def parts():
    with zipfile.ZipFile(io.BytesIO(build_docx({1: 'a.png'}))) as zf:
        return [(entry.filename, zf.read(entry)) for entry in zf.infolist()]


class DocxBoundsTests(unittest.TestCase):
    def assert_preflight_rejected(self, data, error, **limits):
        # No entry may be opened/decompressed before the metadata checks pass.
        with patch.multiple(docx_map, create=True, **limits):
            with patch.object(zipfile.ZipFile, 'open', side_effect=AssertionError('premature materialization')):
                with self.assertRaisesRegex(DocxError, error):
                    map_docx(data)

    def test_expanded_document_and_relationship_limits(self):
        for name in ('word/document.xml', 'word/_rels/document.xml.rels'):
            with self.subTest(name=name):
                data = archive([(n, b' ' * 4097 if n == name else b) for n, b in parts()])
                self.assertLess(len(data), 4096)
                self.assert_preflight_rejected(data, 'docx_xml_too_large', MAX_XML_BYTES=4096)

    def test_expanded_media_limit_including_unreferenced_entries(self):
        for name in ('word/media/a.png', 'word/media/unused.png'):
            with self.subTest(name=name):
                data = archive([(n, b'x' * 4097 if n == name else b) for n, b in parts()]
                               + ([] if name == 'word/media/a.png' else [(name, b'x' * 4097)]))
                self.assert_preflight_rejected(data, 'docx_entry_too_large', MAX_ENTRY_BYTES=4096)

    def test_aggregate_limit_includes_unused_parts(self):
        data = archive(parts() + [('unused1', b'x' * 3000), ('unused2', b'x' * 3000)])
        self.assert_preflight_rejected(data, 'docx_expanded_too_large', MAX_EXPANDED_BYTES=6000)

    def test_entry_count_limit(self):
        self.assert_preflight_rejected(archive(parts()), 'docx_too_many_entries', MAX_ENTRIES=3)

    def test_malformed_xml_is_recoverable(self):
        for name in ('word/document.xml', 'word/_rels/document.xml.rels'):
            with self.subTest(name=name):
                data = archive([(n, b'<broken' if n == name else b) for n, b in parts()])
                with self.assertRaisesRegex(DocxError, 'invalid_docx:ParseError'):
                    map_docx(data)

    def test_repeated_media_cannot_multiply_retained_bytes(self):
        fixture = build_docx({1: 'a.png', 2: 'b.png'}, media_bytes={'a.png': b'x' * 100, 'b.png': b'x' * 100})
        with zipfile.ZipFile(io.BytesIO(fixture)) as zf:
            entries = [(i.filename, zf.read(i).replace(b'media/b.png', b'media/a.png')) for i in zf.infolist()]
        with patch.object(docx_map, 'MAX_IMAGE_BYTES', 199, create=True):
            with self.assertRaisesRegex(DocxError, 'docx_images_too_large'):
                map_docx(archive(entries))

    def test_small_archive_default_limit_reproduction(self):
        data = archive(parts() + [('unused', b'x' * (40 * 1024 * 1024 + 1))])
        self.assertLess(len(data), 50 * 1024)
        with self.assertRaisesRegex(DocxError, 'docx_entry_too_large'):
            map_docx(data)

    def test_exact_expanded_and_result_limits_preserve_format(self):
        entries = parts()
        xml_size = max(len(b) for n, b in entries if n.endswith(('.xml', '.rels')))
        total = sum(len(b) for _, b in entries)
        image = dict(entries)['word/media/a.png']
        with patch.multiple(docx_map, MAX_XML_BYTES=xml_size, MAX_ENTRY_BYTES=xml_size,
                            MAX_EXPANDED_BYTES=total, MAX_ENTRIES=len(entries),
                            MAX_IMAGE_BYTES=len(image), MAX_IMAGES=1):
            mapped = map_docx(archive(entries))
        self.assertEqual(mapped.headings, [1])
        self.assertEqual(vars(mapped.images[0]), dict(week=1, heading='Week 1', position=0,
                         ordinal_in_week=0, rel_id='rId100', media_path='word/media/a.png',
                         bytes=image, mime='image/png'))

    def test_image_count_limits_even_zero_length_media(self):
        with zipfile.ZipFile(io.BytesIO(build_docx({1: 'a.png', 2: 'b.png'}))) as zf:
            fixture = archive([(i.filename, b'' if i.filename.startswith('word/media/') else zf.read(i))
                               for i in zf.infolist()])
        with patch.object(docx_map, 'MAX_IMAGES', 1):
            with self.assertRaisesRegex(DocxError, 'docx_too_many_images'):
                map_docx(fixture)

    def test_entity_expansion_is_rejected_in_both_xml_parts_and_encodings(self):
        xml = '<!DOCTYPE root [<!ENTITY a "expanded">]><root>&a;</root>'
        for encoding in ('utf-8', 'utf-16'):
            for name in ('word/document.xml', 'word/_rels/document.xml.rels'):
                with self.subTest(encoding=encoding, name=name):
                    data = archive([(n, xml.encode(encoding) if n == name else b) for n, b in parts()])
                    with self.assertRaisesRegex(DocxError, 'invalid_docx:doctype'):
                        map_docx(data)

    def test_corrupted_media_crc_is_recoverable(self):
        data = bytearray(build_docx({1: 'a.png'}))
        marker = data.index(b'\x89PNG')
        data[marker] ^= 1
        with self.assertRaisesRegex(DocxError, 'invalid_docx:BadZipFile'):
            map_docx(bytes(data))

    def test_missing_media_still_skips_and_missing_document_is_recoverable(self):
        entries = [(n, b) for n, b in parts() if n != 'word/media/a.png']
        self.assertEqual(map_docx(archive(entries)).headings, [1])
        self.assertEqual(map_docx(archive(entries)).images, [])
        with self.assertRaisesRegex(DocxError, 'invalid_docx:KeyError'):
            map_docx(archive([]))

    def test_bounded_read_checks_bytes_and_closes_stream(self):
        source = io.BytesIO(b'x' * 100)
        zf = Mock()
        zf.open.return_value = source
        with self.assertRaisesRegex(DocxError, 'docx_entry_too_large'):
            docx_map._read_entry(zf, 'synthetic', 10)
        self.assertTrue(source.closed)

    def test_fetch_preserves_compressed_size_boundary_with_local_opener(self):
        class Opener:
            def __init__(self, data):
                self.data = data
                self.read_sizes = []

            def open(self, request, timeout):
                outer = self

                class Response(io.BytesIO):
                    def read(self, count):
                        outer.read_sizes.append(count)
                        return super().read(count)

                return Response(self.data)

        url = 'https://drive.google.com/file/d/' + 'a' * 20
        with patch.object(documents, 'MAX_BYTES', 12):
            opener = Opener(b'PK\x03\x04' + b'x' * 8)
            self.assertEqual(fetch_docx(url, opener=opener), opener.data)
            self.assertEqual(opener.read_sizes, [13])
            oversized = Opener(opener.data + b'x')
            with self.assertRaisesRegex(DocumentUnreadable, 'too_large'):
                fetch_docx(url, opener=oversized)
            self.assertEqual(oversized.read_sizes, [13])

    def test_pipeline_recovers_unreadable_and_processes_next_document(self):
        from contextlib import nullcontext
        from attendance.pipeline import process_linked_documents

        class Conn:
            def __init__(self):
                self.calls = []
                # Capture stores linked-document wrappers with an empty SHA.
                # Both fixture sources are fetched, pending, top-level assets.
                self.source_assets = {
                    i: dict(sha256='', fetch_status='fetched', extraction_status='pending',
                            parent_asset_id=None, parent_status=None)
                    for i in (1, 2)
                }

            def execute(self, sql, params):
                self.calls.append((sql, params))
                return self

            def fetchall(self):
                return [dict(id=i, post_id=i, course_code='FIXTURE', source_url=f'fixture-{i}')
                        for i in (1, 2)]

            def fetchone(self):
                sql, params = self.calls[-1]
                if 'WHERE a.id=%s FOR UPDATE OF a' in sql:
                    return self.source_assets.get(params[0])
                if 'RETURNING id' in sql:
                    return dict(id=3, inserted=True)
                return None

            def transaction(self):
                return nullcontext()

        for name in ('word/document.xml', 'word/_rels/document.xml.rels'):
            for xml, error in ((b'<broken', 'invalid_docx:ParseError'),
                               (b'<?xml version="1.0" encoding="fixture-unknown"?><root/>',
                                'invalid_docx:LookupError')):
                with self.subTest(name=name, error=error):
                    bad = archive([(n, xml if n == name else b) for n, b in parts()])
                    conn = Conn()
                    fetched = []

                    def fetcher(url):
                        fetched.append(url)
                        return bad if url == 'fixture-1' else archive(parts())

                    stats = process_linked_documents(conn, 'FIXTURE-PERIOD', fetcher=fetcher, recheck_minutes=30)
                    self.assertEqual(stats, dict(documents=2, unreadable=1, new_images=1))
                    self.assertEqual(fetched, ['fixture-1', 'fixture-2'])
                    receipts = [params for sql, params in conn.calls if 'INSERT INTO attendance_document_checks' in sql]
                    self.assertEqual(receipts[0], ('FIXTURE-PERIOD', 'FIXTURE', 'fixture-1', error))
                    self.assertEqual(receipts[1][2], 'fixture-2')

    def test_unknown_xml_encoding_is_recoverable_in_both_parts(self):
        for name in ('word/document.xml', 'word/_rels/document.xml.rels'):
            with self.subTest(name=name):
                xml = b'<?xml version="1.0" encoding="fixture-unknown"?><root/>'
                data = archive([(n, xml if n == name else b) for n, b in parts()])
                with self.assertRaisesRegex(DocxError, 'invalid_docx:LookupError'):
                    map_docx(data)

    def test_entry_count_precedes_all_zipinfo_allocations_even_if_eocd_lies(self):
        import struct
        data = archive(parts() + [(f'unused-{i}', b'') for i in range(8)])
        understated = bytearray(data)
        end = understated.rfind(b'PK\x05\x06')
        struct.pack_into('<HH', understated, end + 8, 1, 1)
        for fixture in (data, bytes(understated)):
            with self.subTest(understated=fixture != data):
                allocated = []
                original = zipfile.ZipInfo.__init__

                def counted(instance, *args, **kwargs):
                    allocated.append(args)
                    original(instance, *args, **kwargs)

                with patch.object(docx_map, 'MAX_ENTRIES', 3):
                    with patch.object(zipfile.ZipInfo, '__init__', counted):
                        with self.assertRaisesRegex(DocxError, 'docx_too_many_entries'):
                            map_docx(fixture)
                self.assertEqual(allocated, [])

    def test_directory_preflight_preserves_comments_prefix_and_zip64(self):
        import struct
        normal = archive(parts())
        eocd = normal.rfind(b'PK\x05\x06')
        count, size, offset = struct.unpack_from('<HII', normal, eocd + 10)
        zip64_end = struct.pack('<4sQHHIIQQQQ', b'PK\x06\x06', 44, 45, 45, 0, 0,
                                count, count, size, offset)
        locator = struct.pack('<4sIQI', b'PK\x06\x07', 0, eocd, 1)
        final = bytearray(normal[eocd:])
        struct.pack_into('<HHII', final, 8, 65535, 65535, 0xffffffff, 0xffffffff)
        zip64 = normal[:eocd] + zip64_end + locator + bytes(final)
        comment = b'local fixture comment'
        commented = normal[:eocd + 20] + struct.pack('<H', len(comment)) + comment
        for data in (normal, commented, b'fixture-prefix' + normal, zip64, b'fixture-prefix' + zip64):
            with self.subTest(prefix=data.startswith(b'fixture-prefix'), zip64=b'PK\x06\x06' in data):
                self.assertEqual(map_docx(data).headings, [1])
                with patch.object(docx_map, 'MAX_ENTRIES', len(parts())):
                    self.assertEqual(len(map_docx(data).images), 1)
                with patch.object(docx_map, 'MAX_ENTRIES', len(parts()) - 1):
                    with patch.object(zipfile.ZipFile, '__init__', side_effect=AssertionError('ZipFile allocated')):
                        with self.assertRaisesRegex(DocxError, 'docx_too_many_entries'):
                            map_docx(data)

    def test_malformed_directory_frames_reject_before_zipfile_construction(self):
        import struct
        normal = archive(parts())
        eocd = normal.rfind(b'PK\x05\x06')
        central = normal.find(b'PK\x01\x02')
        bad_length = bytearray(normal)
        struct.pack_into('<H', bad_length, central + 28, 65535)
        bad_signature = bytearray(normal)
        bad_signature[central] ^= 1
        bad_count = bytearray(normal)
        struct.pack_into('<HH', bad_count, eocd + 8, 1, 1)
        bad_size = bytearray(normal)
        struct.pack_into('<I', bad_size, eocd + 12, 0xffffffff)
        for data in (b'', b'PK\x03\x04', bytes(bad_length), bytes(bad_signature), bytes(bad_count), bytes(bad_size)):
            with self.subTest(length=len(data)):
                with patch.object(zipfile.ZipFile, '__init__', side_effect=AssertionError('ZipFile allocated')):
                    with self.assertRaisesRegex(DocxError, 'invalid_docx:BadZipFile'):
                        map_docx(data)

    def test_invalid_directory_name_encoding_is_recoverable(self):
        import struct
        data = bytearray(archive(parts()))
        central = data.find(b'PK\x01\x02')
        flags = struct.unpack_from('<H', data, central + 8)[0]
        struct.pack_into('<H', data, central + 8, flags | 0x800)
        data[central + 46] = 255
        with self.assertRaisesRegex(DocxError, 'invalid_docx:UnicodeDecodeError'):
            map_docx(bytes(data))


if __name__ == '__main__':
    unittest.main()
