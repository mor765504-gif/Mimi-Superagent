"""All fixtures are generated synthetic books; no network or credentials."""
import hashlib
import importlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from adapters.resources import DownloadError, download, verify_epub, verify_pdf
from adapters.resources.safe_paths import UnsafePath, validate_filename, validate_archive_path

PUBLIC_IP = '93.184.216.34'
URL = 'https://books.example.org/file.pdf'


class FakeResponse:
    def __init__(self, body=b'fixture', *, status=200, headers=None, peer_ip=PUBLIC_IP, on_read=None):
        self.body = io.BytesIO(body)
        self.status = status
        self.headers = headers if headers is not None else {'Content-Length': str(len(body)), 'Content-Type': 'application/pdf'}
        self.peer_ip = peer_ip
        self.closed = False
        self.on_read = on_read

    def read(self, size, *, deadline):
        if self.on_read:
            self.on_read()
        return self.body.read(size)

    def close(self):
        self.closed = True


class FakeTransport:
    """Records the pin/deadline contract without doing any I/O outside fixtures."""
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def open(self, url, *, pinned_ips, deadline):
        self.calls.append((url, pinned_ips, deadline))
        return self.responses.pop(0)


class LocalCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=str(Path(tempfile.gettempdir()).resolve()))
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.resolver_calls = []

    def resolver(self, host, port, *, deadline):
        self.resolver_calls.append((host, port, deadline))
        return [PUBLIC_IP]

    def acquire(self, transport, **kwargs):
        return download(kwargs.pop('url', URL), transport=transport,
                        resolver=kwargs.pop('resolver', self.resolver), temp_dir=self.root, **kwargs)

    def rejected(self, transport, code=None, **kwargs):
        with self.assertRaises(DownloadError) as caught:
            self.acquire(transport, **kwargs)
        if code:
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(list(self.root.iterdir()), [])
        return caught.exception


class DownloadTests(LocalCase):
    def test_success_hash_private_random_name_and_pinning(self):
        response = FakeResponse()
        transport = FakeTransport(response)
        result = self.acquire(transport, filename='远端书名.pdf')
        self.assertEqual(result.path.read_bytes(), b'fixture')
        self.assertEqual(result.sha256, hashlib.sha256(b'fixture').hexdigest())
        self.assertEqual(result.bytes, 7)
        self.assertEqual(result.media_type, 'application/pdf')
        self.assertNotIn('远端', result.path.name)
        self.assertEqual(result.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(transport.calls[0][1], (PUBLIC_IP,))
        self.assertEqual(self.resolver_calls[0][2], transport.calls[0][2])
        self.assertTrue(response.closed)

    def test_same_bytes_stable_hash_for_core_dedupe(self):
        a = self.acquire(FakeTransport(FakeResponse()))
        b = self.acquire(FakeTransport(FakeResponse()))
        self.assertEqual(a.sha256, b.sha256)
        self.assertNotEqual(a.path, b.path)  # Core owns byte adoption/dedupe.

    def test_private_and_special_addresses_blocked_before_transport(self):
        for ip in ['127.0.0.1', '10.1.2.3', '192.168.1.1', '172.16.2.2',
                   '169.254.169.254', '100.64.0.1', '0.0.0.0', '224.0.0.1',
                   '::1', 'fe80::1', 'fc00::1', '::ffff:127.0.0.1',
                   '2002:7f00:1::', '192.0.2.1']:
            with self.subTest(ip=ip):
                transport = FakeTransport()
                self.rejected(transport, 'unsafe_address', resolver=lambda *a, **kw: [ip])
                self.assertEqual(transport.calls, [])

    def test_mixed_dns_answers_rejected(self):
        self.rejected(FakeTransport(), 'unsafe_address', resolver=lambda *a, **kw: [PUBLIC_IP, '10.0.0.1'])

    def test_unsafe_urls(self):
        for url in ['file:///private/a.pdf', 'ftp://books.example.org/a', 'http://localhost/a',
                    'http://service.internal/a', 'https://u:p@books.example.org/a',
                    'https://books.example.org\\@127.0.0.1/a', 'https://books.example.org/\nfile',
                    'http://127.0.0.1/a', 'http://[::1]/a', 'https://host/a']:
            with self.subTest(url=url):
                self.rejected(FakeTransport(), url=url)

    def test_redirect_to_private_rechecked(self):
        first = FakeResponse(status=302, headers={'Location': 'http://169.254.169.254/metadata'})
        transport = FakeTransport(first)
        self.rejected(transport, 'unsafe_address')
        self.assertEqual(len(transport.calls), 1)
        self.assertTrue(first.closed)

    def test_redirect_fresh_dns_and_relative_location(self):
        first = FakeResponse(status=302, headers={'Location': '/second.pdf'})
        second = FakeResponse()
        transport = FakeTransport(first, second)
        result = self.acquire(transport)
        self.assertEqual(len(self.resolver_calls), 2)
        self.assertTrue(first.closed and second.closed)
        self.assertEqual(transport.calls[1][0], 'https://books.example.org/second.pdf')
        self.assertEqual(result.bytes, 7)

    def test_dns_rebinding_on_second_hop(self):
        answers = iter([[PUBLIC_IP], ['127.0.0.1']])
        first = FakeResponse(status=302, headers={'Location': '/second.pdf'})
        transport = FakeTransport(first)
        self.rejected(transport, 'unsafe_address', resolver=lambda *a, **kw: next(answers))
        self.assertEqual(len(transport.calls), 1)

    def test_peer_must_match_pin(self):
        response = FakeResponse(peer_ip='8.8.8.8')
        self.rejected(FakeTransport(response), 'peer_mismatch')
        self.assertTrue(response.closed)

    def test_redirect_limit(self):
        responses = [FakeResponse(status=302, headers={'Location': '/loop.pdf'}) for _ in range(6)]
        self.rejected(FakeTransport(*responses), 'redirect_limit')
        self.assertTrue(all(r.closed for r in responses))

    def test_five_redirects_allowed(self):
        transport = FakeTransport(*[FakeResponse(status=302, headers={'Location': '/next.pdf'})
                                    for _ in range(5)], FakeResponse())
        self.assertEqual(self.acquire(transport).bytes, 7)
        self.assertEqual(len(transport.calls), 6)

    def test_redirect_controls_refused_before_urljoin(self):
        self.rejected(FakeTransport(FakeResponse(status=302, headers={'Location': '\nhttp://books.example.org/a'})), 'invalid_redirect')

    def test_literal_public_ip_bypasses_dns_but_still_pinned(self):
        transport = FakeTransport(FakeResponse())
        self.acquire(transport, url='https://' + PUBLIC_IP + '/a.pdf')
        self.assertFalse(self.resolver_calls)
        self.assertEqual(transport.calls[0][1], (PUBLIC_IP,))

    def test_empty_dns_fails_closed(self):
        self.rejected(FakeTransport(), 'dns_unavailable', resolver=lambda *a, **kw: [])

    def test_traversal_filename_and_content_disposition(self):
        for filename in ['../bad.pdf', '/tmp/bad.pdf', '..\\bad.pdf', '%2e%2e%2fbad.pdf', 'C:bad.pdf', 'a\x00.pdf']:
            with self.subTest(filename=filename):
                self.rejected(FakeTransport(), filename=filename)
                response = FakeResponse(headers={'Content-Disposition': 'attachment; filename="' + filename + '"'})
                self.rejected(FakeTransport(response))
        response = FakeResponse(headers={'Content-Disposition': "attachment; filename*=UTF-8''..%2Fbad.pdf"})
        self.rejected(FakeTransport(response))
        self.rejected(FakeTransport(FakeResponse()), url='https://books.example.org/%2e%2e%2fbad.pdf')

    def test_size_limit_declared_and_streamed(self):
        for headers in [{'Content-Length': '7'}, {}]:
            error = self.rejected(FakeTransport(FakeResponse(headers=headers)), 'resource_limit', max_bytes=3)
            self.assertEqual(error.status, 'needs_user')

    def test_exact_size_limit(self):
        result = self.acquire(FakeTransport(FakeResponse(headers={})), max_bytes=7)
        self.assertEqual(result.bytes, 7)

    def test_truncated_length_and_excess_length(self):
        self.rejected(FakeTransport(FakeResponse(headers={'Content-Length': '20'})), 'truncated')
        self.rejected(FakeTransport(FakeResponse(headers={'Content-Length': '3'})), 'length_mismatch')
        self.rejected(FakeTransport(FakeResponse(body=b'', headers={})), 'truncated')

    def test_framing_failure_without_content_length(self):
        def broken():
            raise OSError('private transport message')
        error = self.rejected(FakeTransport(FakeResponse(headers={}, on_read=broken)), 'acquisition_failed')
        self.assertNotIn('private', str(error))

    def test_cancel_mid_stream_and_after_eof(self):
        cancelled = [False]
        response = FakeResponse(on_read=lambda: cancelled.__setitem__(0, True))
        self.rejected(FakeTransport(response), 'cancelled', cancelled=lambda: cancelled[0])
        self.assertTrue(response.closed)
        response = FakeResponse()
        close = response.close
        def cancel_on_close():
            close()
            cancelled[0] = True
        response.close = cancel_on_close
        cancelled[0] = False
        self.rejected(FakeTransport(response), 'cancelled', cancelled=lambda: cancelled[0])

    def test_pre_cancelled_no_io(self):
        transport = FakeTransport()
        self.rejected(transport, 'cancelled', cancelled=lambda: True)
        self.assertFalse(transport.calls)

    def test_deadline_across_read_and_resolution(self):
        now = [10.0]
        response = FakeResponse(on_read=lambda: now.__setitem__(0, 15.0))
        with patch.object(importlib.import_module('adapters.resources.download').time, 'monotonic', side_effect=lambda: now[0]):
            self.rejected(FakeTransport(response), 'resource_limit', timeout=5)
        now[0] = 10.0
        def slow_resolve(*args, **kwargs):
            now[0] = 15.0
            return [PUBLIC_IP]
        transport = FakeTransport()
        with patch.object(importlib.import_module('adapters.resources.download').time, 'monotonic', side_effect=lambda: now[0]):
            self.rejected(transport, 'resource_limit', timeout=5, resolver=slow_resolve)
        self.assertFalse(transport.calls)

    def test_transport_timeout_closes_and_cleans(self):
        def timeout():
            raise TimeoutError()
        response = FakeResponse(on_read=timeout)
        self.rejected(FakeTransport(response), 'resource_limit')
        self.assertTrue(response.closed)

    def test_partial_file_removed_after_second_read_failure(self):
        reads = [0]
        def fail_second():
            reads[0] += 1
            if reads[0] == 2:
                self.assertEqual(len(list(self.root.iterdir())), 1)
                self.assertEqual(next(self.root.iterdir()).stat().st_size, 65536)
                raise OSError('framing failure')
        response = FakeResponse(body=b'x' * 70000, on_read=fail_second)
        self.rejected(FakeTransport(response), 'acquisition_failed')
        self.assertTrue(response.closed)

    def test_partial_file_removed_after_second_read_cancel(self):
        reads = [0]
        def read():
            reads[0] += 1
        response = FakeResponse(body=b'x' * 70000, on_read=read)
        self.rejected(FakeTransport(response), 'cancelled', cancelled=lambda: reads[0] >= 2)

    def test_close_failure_does_not_return_artifact(self):
        response = FakeResponse()
        response.close = lambda: (_ for _ in ()).throw(OSError('close failed'))
        self.rejected(FakeTransport(response), 'acquisition_failed')

    def test_invalid_limits(self):
        for kwargs in [{'max_bytes': 0}, {'max_bytes': -1}, {'timeout': float('inf')},
                       {'timeout': float('nan')}, {'timeout': 0}]:
            self.rejected(FakeTransport(), 'invalid_limit', **kwargs)

    def test_bad_framing_and_encoding(self):
        for headers in [{'Content-Length': '-1'}, {'Content-Length': '7,7'},
                        {'Content-Length': '7', 'content-length': '8'},
                        {'Content-Length': '7', 'Transfer-Encoding': 'chunked'},
                        {'Content-Encoding': 'gzip'}, {'Content-Type': 'text/html'}]:
            with self.subTest(headers=headers):
                self.rejected(FakeTransport(FakeResponse(headers=headers)))

    def test_symlink_directory_refused(self):
        outside = self.root / 'outside'
        outside.mkdir()
        symlink = self.root / 'linked'
        symlink.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(DownloadError):
            download(URL, transport=FakeTransport(FakeResponse()), resolver=self.resolver, temp_dir=symlink)
        self.assertEqual(list(outside.iterdir()), [])

    def test_world_writable_directory_refused(self):
        self.root.chmod(0o777)
        self.rejected(FakeTransport(FakeResponse()))
        self.root.chmod(0o700)


def pdf_fixture(title='Synthetic Book', author='Fixture Author'):
    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.add_metadata({'/Title': title, '/Author': author})
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def pdf_content_fixture(*, compressed=False, truncate_compressed=False):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, EncodedStreamObject, NameObject
    import zlib
    writer = PdfWriter()
    page = writer.add_blank_page(width=72, height=72)
    content = b'0 0 m 20 20 l S\n'
    if compressed:
        stream = EncodedStreamObject()
        stream[NameObject('/Filter')] = NameObject('/FlateDecode')
        encoded = zlib.compress(content)
        stream._data = encoded[:-3] if truncate_compressed else encoded
    else:
        stream = DecodedStreamObject()
        stream.set_data(content)
    page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def epub_fixture(*, extra=None, spine='chapter', href='chapter.xhtml', chapter=None,
                 mimetype=b'application/epub+zip', opf=None, container=None, compress=False):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('mimetype', mimetype)
        archive.writestr('META-INF/container.xml', container or '''<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>''')
        archive.writestr('OEBPS/book.opf', opf or f'''<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>合成测试书</dc:title><dc:creator>测试作者</dc:creator><dc:language>zh</dc:language><dc:identifier id="id">urn:uuid:fixture</dc:identifier></metadata><manifest><item id="chapter" href="{href}" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="{spine}"/></spine></package>''')
        archive.writestr('OEBPS/chapter.xhtml', chapter or '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Fixture</title></head><body><p>合成内容。</p></body></html>')
        for name, body in (extra or {}).items():
            archive.writestr(name, body, compress_type=zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED)
    return output.getvalue()


class VerificationTests(LocalCase):
    def verify(self, data, fmt='pdf', **kwargs):
        path = self.root / ('fixture.' + fmt)
        path.write_bytes(data)
        return (verify_pdf if fmt == 'pdf' else verify_epub)(path, **kwargs)

    def test_html_pdf_spoof(self):
        self.assertEqual(self.verify(b'<html>login</html>')['format_integrity'], 'invalid')

    def test_corrupt_pdf_and_truncated_pdf(self):
        for data in [b'%PDF-1.7\ncorrupt\n%%EOF', pdf_fixture()[:-12]]:
            self.assertEqual(self.verify(data)['format_integrity'], 'invalid')

    def test_pdf_content_stream_corrupt_with_eof_and_xref_preserved(self):
        intact = pdf_content_fixture()
        corrupt = intact.replace(b'endstream', b'         ')
        self.assertEqual(len(intact), len(corrupt))
        self.assertTrue(corrupt.rstrip().endswith(b'%%EOF'))
        self.assertEqual(self.verify(corrupt)['format_integrity'], 'invalid')

    def test_pdf_truncated_flate_stream_inside_valid_envelope(self):
        data = pdf_content_fixture(compressed=True, truncate_compressed=True)
        self.assertTrue(data.rstrip().endswith(b'%%EOF'))
        self.assertEqual(self.verify(data)['format_integrity'], 'invalid')

    def test_valid_pdf_content_stream_plain_and_flate(self):
        for compressed in (False, True):
            self.assertEqual(self.verify(pdf_content_fixture(compressed=compressed))['format_integrity'], 'valid')

    def test_pdf_content_decode_limit_fails_closed(self):
        with patch('adapters.resources.pdf_verify.MAX_CONTENT_BYTES', 4):
            result = self.verify(pdf_content_fixture(compressed=True))
        self.assertEqual(result['format_integrity'], 'unknown')
        self.assertTrue(result['evidence'])

    def test_pdf_unsupported_content_filter_fails_closed(self):
        data = pdf_content_fixture(compressed=True).replace(b'/FlateDecode', b'/DummyDecode')
        result = self.verify(data)
        self.assertEqual(result['format_integrity'], 'unknown')
        self.assertEqual(result['identity_status'], 'uncertain')

    def test_valid_pdf_identity_uncertain_and_completeness_unknown(self):
        result = self.verify(pdf_fixture(), source_access='full')
        self.assertEqual(result['format_integrity'], 'valid')
        self.assertEqual(result['identity_status'], 'uncertain')
        self.assertEqual(result['completeness_status'], 'unknown')

    def test_pdf_identity_separate_and_preview(self):
        expected = {'title': 'Synthetic Book', 'author': 'Fixture Author'}
        result = self.verify(pdf_fixture(), expected=expected, source_access='preview')
        self.assertEqual(result['identity_status'], 'matched')
        self.assertEqual(result['completeness_status'], 'partial')
        result = self.verify(pdf_fixture(), expected={'title': 'Synthetic Book'})
        self.assertEqual(result['identity_status'], 'uncertain')
        result = self.verify(pdf_fixture(), expected={**expected, 'translator': 'Missing'})
        self.assertEqual(result['identity_status'], 'uncertain')
        result = self.verify(pdf_fixture(), expected={'author': 'Other author'})
        self.assertEqual(result['identity_status'], 'mismatch')

    def test_pdf_parser_missing_fails_closed(self):
        data = pdf_fixture()
        with patch('adapters.resources.pdf_verify.importlib.import_module', side_effect=ImportError):
            result = self.verify(data)
        self.assertEqual(result['format_integrity'], 'unknown')
        self.assertEqual(result['identity_status'], 'uncertain')

    def test_encrypted_pdf_not_bypassed(self):
        from pypdf import PdfWriter
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        writer.encrypt('fixture-password')
        stream = io.BytesIO()
        writer.write(stream)
        result = self.verify(stream.getvalue())
        self.assertEqual(result['format_integrity'], 'unknown')

    def test_valid_epub_matched_separate_completeness(self):
        result = self.verify(epub_fixture(), 'epub', expected={'title': '合成测试书', 'author': '测试作者'}, source_access='direct_download')
        self.assertEqual(result['format_integrity'], 'valid')
        self.assertEqual(result['identity_status'], 'matched')
        self.assertEqual(result['completeness_status'], 'unknown')
        result = self.verify(epub_fixture(), 'epub', source_access='preview')
        self.assertEqual(result['completeness_status'], 'partial')
        self.assertEqual(result['identity_status'], 'uncertain')

    def test_epub_mismatch_not_promoted(self):
        result = self.verify(epub_fixture(), 'epub', expected={'title': '合成测试书', 'author': '其他作者'})
        self.assertEqual(result['identity_status'], 'mismatch')
        self.assertEqual(result['format_integrity'], 'valid')

    def test_epub_path_traversal(self):
        for name in ['../escape', '/absolute', 'C:/absolute', 'dir\\..\\escape', 'a/../../b', '%2e%2e/escape']:
            with self.subTest(name=name):
                self.assertEqual(self.verify(epub_fixture(extra={name: 'bad'}), 'epub')['format_integrity'], 'invalid')

    def test_epub_bomb_entry_total_and_count_limits(self):
        result = self.verify(epub_fixture(extra={'bomb': b'0' * 2000000}, compress=True), 'epub')
        self.assertEqual(result['format_integrity'], 'invalid')
        for limit, value in [('MAX_ENTRIES', 2), ('MAX_ENTRY_BYTES', 8), ('MAX_EXPANDED_BYTES', 200), ('MAX_XML_BYTES', 8)]:
            with self.subTest(limit=limit), patch('adapters.resources.epub_verify.' + limit, value):
                self.assertEqual(self.verify(epub_fixture(), 'epub')['format_integrity'], 'invalid')

    def test_epub_broken_opf_spine_and_refs(self):
        variants = [epub_fixture(spine='missing'), epub_fixture(href='missing.xhtml'),
                    epub_fixture(href='../../escape'), epub_fixture(href='https://remote.org/book'),
                    epub_fixture(opf='<broken>'), epub_fixture(container='<broken>'),
                    epub_fixture(chapter='<html>login</html>'), epub_fixture(mimetype=b'text/html')]
        for data in variants:
            self.assertEqual(self.verify(data, 'epub')['format_integrity'], 'invalid')

    def test_epub_truncated_html_crc(self):
        good = epub_fixture()
        corrupt = good.replace('合成内容。'.encode(), '破损内容。'.encode(), 1)
        for data in [good[:-30], b'<html>login</html>', corrupt]:
            self.assertEqual(self.verify(data, 'epub')['format_integrity'], 'invalid')

    def test_epub_xml_entities_rejected(self):
        xml = '<!DOCTYPE a [<!ENTITY ex SYSTEM "file:///etc/passwd">]><a>&ex;</a>'
        self.assertEqual(self.verify(epub_fixture(opf=xml), 'epub')['format_integrity'], 'invalid')

    def test_epub_missing_required_metadata_or_spine(self):
        data = epub_fixture()
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            opf = archive.read('OEBPS/book.opf').decode()
        for xml in [opf.replace('<dc:language>zh</dc:language>', ''),
                    opf.replace('<itemref idref="chapter"/>', ''),
                    opf.replace('unique-identifier="id"', 'unique-identifier="missing"')]:
            self.assertEqual(self.verify(epub_fixture(opf=xml), 'epub')['format_integrity'], 'invalid')

    def test_epub_translator_does_not_become_author(self):
        with zipfile.ZipFile(io.BytesIO(epub_fixture())) as archive:
            opf = archive.read('OEBPS/book.opf').decode()
        opf = opf.replace('<dc:creator>测试作者</dc:creator>',
                          '<dc:creator xmlns:opf="http://www.idpf.org/2007/opf" opf:role="trl">测试译者</dc:creator>')
        result = self.verify(epub_fixture(opf=opf), 'epub', expected={'title': '合成测试书', 'author': '测试译者'})
        self.assertEqual(result['identity_status'], 'uncertain')
        self.assertNotIn('author', result['metadata'])
        self.assertEqual(result['metadata']['translator'], '测试译者')

    def test_epub_isbn_conflicts_not_silently_overwritten(self):
        with zipfile.ZipFile(io.BytesIO(epub_fixture())) as archive:
            opf = archive.read('OEBPS/book.opf').decode()
        opf = opf.replace('</metadata>', '<dc:identifier>urn:isbn:9780306406157</dc:identifier><dc:identifier>urn:isbn:9783161484100</dc:identifier></metadata>')
        result = self.verify(epub_fixture(opf=opf), 'epub', expected={'isbn': '9783161484100'})
        self.assertEqual(result['identity_status'], 'uncertain')

    def test_empty_or_invalid_isbn_never_matches(self):
        with zipfile.ZipFile(io.BytesIO(epub_fixture())) as archive:
            opf = archive.read('OEBPS/book.opf').decode()
        opf = opf.replace('urn:uuid:fixture', 'urn:isbn:fake')
        result = self.verify(epub_fixture(opf=opf), 'epub', expected={'isbn': 'fake'})
        self.assertEqual(result['identity_status'], 'uncertain')

    def test_epub_duplicate_entry_rejected(self):
        import warnings
        data = io.BytesIO(epub_fixture())
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            with zipfile.ZipFile(data, 'a') as archive:
                archive.writestr('OEBPS/chapter.xhtml', 'duplicate')
        self.assertEqual(self.verify(data.getvalue(), 'epub')['format_integrity'], 'invalid')

    def test_epub_symlink_entry_rejected(self):
        buffer = io.BytesIO(epub_fixture())
        with zipfile.ZipFile(buffer, 'a') as archive:
            info = zipfile.ZipInfo('OEBPS/link')
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            archive.writestr(info, '../../escape')
        self.assertEqual(self.verify(buffer.getvalue(), 'epub')['format_integrity'], 'invalid')

    def test_download_then_verify_generated_pdf_and_epub(self):
        for media, data, verifier in [('application/pdf', pdf_fixture(), verify_pdf),
                                      ('application/epub+zip', epub_fixture(), verify_epub)]:
            response = FakeResponse(data, headers={'Content-Type': media, 'Content-Length': str(len(data))})
            acquired = self.acquire(FakeTransport(response))
            verified = verifier(acquired.path)
            self.assertEqual(verified['format_integrity'], 'valid')
            self.assertEqual(verified['identity_status'], 'uncertain')
            self.assertEqual(verified['completeness_status'], 'unknown')

    def test_symlink_file_refused(self):
        original = self.root / 'original.pdf'
        original.write_bytes(pdf_fixture())
        link = self.root / 'link.pdf'
        link.symlink_to(original)
        self.assertEqual(verify_pdf(link)['format_integrity'], 'unknown')


if __name__ == '__main__':
    unittest.main()
