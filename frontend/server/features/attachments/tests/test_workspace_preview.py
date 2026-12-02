"""Real HTTP server + MGRS path validation + symlink-escape tests for workspace preview."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request as UrlRequest, urlopen
from unittest.mock import patch
import zipfile

FRONTEND_DIR = Path(__file__).resolve().parents[4]
if str(FRONTEND_DIR) not in sys.path:
    sys.path.insert(0, str(FRONTEND_DIR))

from server.app import App, create_server
from server.features.attachments.feature import register as register_attachments
from server.features.attachments import workspace_preview
from server.shared.materials import MaterialAdapterError


def _make_zip_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _make_targz_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _make_epub_bytes() -> bytes:
    return _make_zip_bytes({
        'mimetype': b'application/epub+zip',
        'META-INF/container.xml': (
            b'<?xml version="1.0"?>'
            b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            b'<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            b'</container>'
        ),
        'OEBPS/content.opf': (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            b'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            b'<dc:title>Doxa Field Manual</dc:title>'
            b'<dc:creator>Mimi Research</dc:creator>'
            b'<dc:language>en</dc:language>'
            b'</metadata>'
            b'<manifest><item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            b'<spine><itemref idref="ch1"/></spine>'
            b'</package>'
        ),
        'OEBPS/ch1.xhtml': b'<html><body><h1>Chapter 1</h1><p>Field notes.</p></body></html>',
    })


def _make_docx_bytes() -> bytes:
    return _make_zip_bytes({
        'word/document.xml': (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            b'<w:body><w:p><w:r><w:t>Hello Mimi DOCX</w:t></w:r></w:p></w:body>'
            b'</w:document>'
        ),
    })


class WorkspacePreviewServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.ws_a = self.root / 'ws-a'
        self.ws_b = self.root / 'ws-b'
        self.outside = self.root / 'outside-secret'
        self.ws_a.mkdir()
        self.ws_b.mkdir()
        self.outside.mkdir()

        # Populate session A workspace with real multi-type files
        (self.ws_a / 'src').mkdir()
        (self.ws_a / 'src' / 'main.py').write_text('def greet(name):\n    return f"hi {name}"\n', encoding='utf-8')
        (self.ws_a / 'notes.md').write_text('---\ntitle: Notes\n---\n# Heading One\nHello world\n', encoding='utf-8')
        (self.ws_a / 'data.csv').write_text('id,code\n1,0042\n', encoding='utf-8')
        (self.ws_a / 'bundle.zip').write_bytes(_make_zip_bytes({'a.txt': b'hello', 'dir/b.txt': b'world'}))
        (self.ws_a / 'bundle.tar.gz').write_bytes(_make_targz_bytes({'tar_entry.txt': b'tar-content'}))
        (self.ws_a / 'book.epub').write_bytes(_make_epub_bytes())
        (self.ws_a / 'memo.docx').write_bytes(_make_docx_bytes())
        (self.ws_a / '.env').write_text('API_SECRET=do_not_leak\n', encoding='utf-8')
        (self.ws_a / 'private.key').write_text('-----BEGIN PRIVATE KEY-----\n', encoding='utf-8')

        # Populate outside secret + symlink inside ws_a pointing outside
        (self.outside / 'secret.txt').write_text('TOP_SECRET_OUTSIDE', encoding='utf-8')
        os.symlink(self.outside / 'secret.txt', self.ws_a / 'escape_link.txt')
        os.symlink(self.outside, self.ws_a / 'escape_dir')

        # Session B workspace
        (self.ws_b / 'b_only.txt').write_text('session b data', encoding='utf-8')

        self.app = App(root=FRONTEND_DIR, fixture=False)
        self.app.services['workspace_roots'] = {
            ('owner-a', 'default', 'sess-a'): self.ws_a,
            ('owner-b', 'default', 'sess-b'): self.ws_b,
        }

        def auth_resolver(request):
            tok = request.headers.get('X-Test-Auth')
            if tok == 'owner-a':
                return {
                    'authenticated': True,
                    'principal': 'owner-a',
                    'profile': 'default',
                    'allowed_sessions': ['sess-a'],
                    'allowed_seats': [],
                }
            if tok == 'owner-b':
                return {
                    'authenticated': True,
                    'principal': 'owner-b',
                    'profile': 'default',
                    'allowed_sessions': ['sess-b'],
                    'allowed_seats': [],
                }
            return {'authenticated': False, 'principal': None, 'profile': None, 'allowed_sessions': [], 'allowed_seats': []}

        self.app.auth_provider = auth_resolver
        self.app.services['connections_auth'] = auth_resolver
        register_attachments(self.app)
        self.server = create_server(self.app, port=0)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)

    def _get(self, path: str, auth: str | None = 'owner-a'):
        headers = {'Host': f'127.0.0.1:{self.port}'}
        if auth:
            headers['X-Test-Auth'] = auth
        req = UrlRequest(f'http://127.0.0.1:{self.port}{path}', headers=headers, method='GET')
        try:
            with urlopen(req, timeout=5) as resp:
                return resp.status, {key.lower(): value for key, value in resp.headers.items()}, resp.read()
        except HTTPError as err:
            return err.code, {key.lower(): value for key, value in err.headers.items()}, err.read()

    def test_list_stat_read_raw_and_meta_real_files(self):
        st, _, raw = self._get('/api/features/attachments/workspace/list?session_id=sess-a')
        self.assertEqual(st, 200)
        listed = json.loads(raw)
        names = [e['name'] for e in listed['entries']]
        self.assertIn('notes.md', names)
        self.assertIn('src', names)
        # Sensitive files & escaping symlinks are omitted from directory listing
        self.assertNotIn('.env', names)
        self.assertNotIn('private.key', names)
        self.assertNotIn('escape_link.txt', names)
        self.assertNotIn('escape_dir', names)

        st, _, raw = self._get('/api/features/attachments/workspace/read?session_id=sess-a&path=src/main.py&offset=2&limit=1')
        self.assertEqual(st, 200)
        read_res = json.loads(raw)
        self.assertEqual(read_res['text'], '    return f"hi {name}"')
        self.assertEqual(read_res['total_lines'], 2)
        self.assertTrue(read_res['eof'])

        st, hdrs, raw_bytes = self._get('/api/features/attachments/workspace/raw?session_id=sess-a&path=data.csv')
        self.assertEqual(st, 200)
        self.assertEqual(raw_bytes.decode('utf-8'), 'id,code\n1,0042\n')
        self.assertTrue(hdrs.get('x-mimi-resource-version'))
        self.assertTrue(hdrs.get('x-mimi-resource-sha256'))

        st, _, raw_meta = self._get('/api/features/attachments/workspace/meta?session_id=sess-a&path=bundle.tar.gz')
        self.assertEqual(st, 200)
        meta_tar = json.loads(raw_meta)
        self.assertEqual([e['name'] for e in meta_tar['archiveEntries']], ['tar_entry.txt'])

        st, _, raw_epub = self._get('/api/features/attachments/workspace/meta?session_id=sess-a&path=book.epub')
        self.assertEqual(st, 200)
        epub_meta = json.loads(raw_epub)
        self.assertEqual(epub_meta['epub']['title'], 'Doxa Field Manual')
        self.assertEqual(epub_meta['epub']['creator'], 'Mimi Research')

        st, _, raw_docx = self._get('/api/features/attachments/workspace/meta?session_id=sess-a&path=memo.docx')
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw_docx)['paragraphs'], ['Hello Mimi DOCX'])

    def test_mgrs_cross_session_traversal_symlink_escape_and_secrets_denied(self):
        # Unauthenticated rejected (401)
        st, _, _ = self._get('/api/features/attachments/workspace/read?session_id=sess-a&path=notes.md', auth=None)
        self.assertEqual(st, 401)

        # Cross-session rejected (403)
        st, _, body = self._get('/api/features/attachments/workspace/read?session_id=sess-a&path=notes.md', auth='owner-b')
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(body)['error']['code'], 'session_forbidden')

        # Path traversal & absolute path rejected (403)
        for bad_path in ('../outside-secret/secret.txt', '/etc/passwd', 'src/../../outside-secret/secret.txt', 'C:\\secret.txt'):
            st, _, _ = self._get(f'/api/features/attachments/workspace/read?session_id=sess-a&path={bad_path}')
            self.assertEqual(st, 403, f'Expected 403 for {bad_path}')

        # Symlink escape rejected (403 symlink_escape_forbidden) across all endpoints
        for op in ('stat', 'read', 'raw', 'meta'):
            st, _, body = self._get(f'/api/features/attachments/workspace/{op}?session_id=sess-a&path=escape_link.txt')
            self.assertEqual(st, 403)
            self.assertEqual(json.loads(body)['error']['code'], 'symlink_escape_forbidden')

        st, _, body = self._get('/api/features/attachments/workspace/list?session_id=sess-a&path=escape_dir')
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(body)['error']['code'], 'symlink_escape_forbidden')

        # Zero-secret files rejected (403 sensitive_file_forbidden)
        for secret_file in ('.env', 'private.key'):
            st, _, body = self._get(f'/api/features/attachments/workspace/read?session_id=sess-a&path={secret_file}')
            self.assertEqual(st, 403)
            self.assertEqual(json.loads(body)['error']['code'], 'sensitive_file_forbidden')


    def _workspace(self, operation, path, **kwargs):
        return self._get('/api/features/attachments/workspace/' + operation + '?' + urlencode({
            'session_id': 'sess-a', 'path': path, **kwargs,
        }))

    def test_regular_formats_preserve_bytes_and_active_markup_is_download_only(self):
        formats = {
            'sample.pdf': ('application/pdf', b'%PDF-1.4\n%%EOF'),
            'sample.html': ('text/html', b'<!doctype html><h1>HTML</h1>'),
            'sample.xhtml': ('application/xhtml+xml', b'<html xmlns="http://www.w3.org/1999/xhtml"/>'),
            'sample.svg': ('image/svg+xml', b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
            'sample.png': ('image/png', base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aH9sAAAAASUVORK5CYII=')),
            'sample.wav': ('audio/wav', b'RIFF\x24\0\0\0WAVEfmt '),
            'sample.mp4': ('video/mp4', b'\0\0\0\x18ftypmp42'),
            'sample.json': ('application/json', b'{"sample":true}'),
            'sample.yaml': ('application/yaml', b'sample: true'),
            'sample.py': ('text/x-python', b'print("sample")'),
            'sample.md': ('text/markdown', b'# Sample'),
            'sample.csv': ('text/csv', b'code,name\n0001,item'),
            'sample.xlsx': (
                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                _make_zip_bytes({'xl/worksheets/sheet1.xml': b'<worksheet/>'}),
            ),
            'sample.pptx': (
                'application/vnd.openxmlformats-officedocument.presentationml.presentation',
                _make_zip_bytes({'ppt/slides/slide1.xml': b'<p:sld xmlns:p="urn:example"/>'}),
            ),
        }
        for name, (mime, data) in formats.items():
            with self.subTest(name=name):
                (self.ws_a / name).write_bytes(data)
                status, headers, raw = self._workspace('raw', name)
                self.assertEqual(status, 200)
                self.assertEqual(headers['content-type'], mime)
                self.assertEqual(headers['x-content-type-options'], 'nosniff')
                self.assertEqual(headers['cache-control'], 'no-store')
                self.assertEqual(headers['referrer-policy'], 'no-referrer')
                self.assertEqual(headers['x-mimi-resource-sha256'], hashlib.sha256(data).hexdigest())
                self.assertEqual(raw, data)
                if name.endswith(('.html', '.xhtml', '.svg')):
                    self.assertTrue(headers['content-disposition'].startswith('attachment;'))
                    self.assertIn('sandbox;', headers['content-security-policy'])
                    self.assertIn("default-src 'none'", headers['content-security-policy'])
                elif name.endswith(('.pdf', '.png', '.wav', '.mp4')):
                    self.assertTrue(headers['content-disposition'].startswith('inline;'))

    def test_workspace_rejects_all_symlinks_and_special_files(self):
        (self.ws_a / 'inside.txt').symlink_to('notes.md')
        (self.ws_a / 'inside-dir').symlink_to('src', target_is_directory=True)
        os.mkfifo(self.ws_a / 'pipe')
        status, _, body = self._workspace('list', '.')
        self.assertEqual(status, 200)
        self.assertFalse({'inside.txt', 'inside-dir', 'pipe'} & {entry['name'] for entry in json.loads(body)['entries']})
        for operation in ('stat', 'read', 'raw', 'meta'):
            for name in ('inside.txt', 'inside-dir/main.py', 'escape_dir/secret.txt'):
                with self.subTest(operation=operation, name=name):
                    status, _, body = self._workspace(operation, name)
                    self.assertEqual(status, 403)
                    self.assertEqual(json.loads(body)['error']['code'], 'symlink_escape_forbidden')
            self.assertEqual(self._workspace(operation, 'pipe')[0], 400)
        alias = self.root / 'alias'
        alias.symlink_to(self.ws_a, target_is_directory=True)
        self.app.services['workspace_roots'][('owner-a', 'default', 'sess-a')] = alias
        self.assertEqual(self._workspace('read', 'notes.md')[0], 403)

    def test_workspace_uses_descriptor_chain_and_caps_live_reads(self):
        real_open = os.open
        calls = []

        def record(name, flags, *args, **kwargs):
            calls.append((name, flags, kwargs.get('dir_fd')))
            return real_open(name, flags, *args, **kwargs)

        with patch.object(workspace_preview.os, 'open', side_effect=record):
            self.assertEqual(self._workspace('read', 'src/main.py')[0], 200)
        self.assertEqual([call[0] for call in calls[-2:]], ['src', 'main.py'])
        for _, flags, parent in calls[1:]:
            self.assertTrue(flags & os.O_NOFOLLOW)
            self.assertIsNotNone(parent)

        file = self.ws_a / 'growing.txt'
        file.write_bytes(b'1234')
        with file.open('rb') as stream:
            before = os.fstat(stream.fileno())
            file.write_bytes(b'12345678')
            with self.assertRaises(MaterialAdapterError) as fault:
                workspace_preview._read_file(stream.fileno(), before, 4)
        self.assertEqual(fault.exception.status, 413)

    def test_archive_policy_rejects_unsafe_members_and_expansion(self):
        linked_zip = io.BytesIO()
        with zipfile.ZipFile(linked_zip, 'w') as archive:
            link = zipfile.ZipInfo('link')
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, b'plain.txt')

        linked_tar = io.BytesIO()
        with tarfile.open(fileobj=linked_tar, mode='w') as archive:
            link = tarfile.TarInfo('link')
            link.type = tarfile.LNKTYPE
            link.linkname = 'plain.txt'
            archive.addfile(link)

        samples = {
            'unsafe.zip': (_make_zip_bytes({'../entry.txt': b'entry'}), 422, 'unsafe_archive_member'),
            'unsigned-path.zip': (_make_zip_bytes({'C:/entry.txt': b'entry'}), 422, 'unsafe_archive_member'),
            'linked.zip': (linked_zip.getvalue(), 422, 'unsafe_archive_member'),
            'linked.tar': (linked_tar.getvalue(), 422, 'unsafe_archive_member'),
            'unsafe.tgz': (_make_targz_bytes({'../entry.txt': b'entry'}), 422, 'unsafe_archive_member'),
            'oversize.zip': (_make_zip_bytes({'entry.txt': b'0' * 512}), 413, 'archive_preview_limit'),
            'oversize.tar.gz': (_make_targz_bytes({'entry.txt': b'0' * 512}), 413, 'archive_preview_limit'),
            'broken.zip': (b'not a ZIP', 422, 'invalid_preview_archive'),
        }
        for name, (data, expected, code) in samples.items():
            (self.ws_a / name).write_bytes(data)
            with patch.object(workspace_preview, 'MAX_ARCHIVE_MEMBER_BYTES', 128), self.subTest(name=name):
                for operation in ('raw', 'meta'):
                    status, _, body = self._workspace(operation, name)
                    self.assertEqual(status, expected)
                    self.assertEqual(json.loads(body)['error']['code'], code)
                status, hdr, raw = self._workspace('raw', name, download='1')
                self.assertEqual(status, 200)
                self.assertEqual(raw, data)
                self.assertTrue(hdr['content-disposition'].startswith('attachment;'))
        with patch.object(workspace_preview, 'MAX_ARCHIVE_EXPANDED_BYTES', 1024):
            self.assertEqual(self._workspace('raw', 'bundle.tar.gz')[0], 413)

    def test_archive_budget_checks_total_count_and_actual_deflate_bytes(self):
        data = _make_zip_bytes({'one.txt': b'a' * 12, 'two.txt': b'b' * 12})
        (self.ws_a / 'count.zip').write_bytes(data)
        with patch.object(workspace_preview, 'MAX_ARCHIVE_ENTRIES', 1):
            self.assertEqual(self._workspace('raw', 'count.zip')[0], 413)
        with patch.object(workspace_preview, 'MAX_ARCHIVE_EXPANDED_BYTES', 23):
            self.assertEqual(self._workspace('raw', 'count.zip')[0], 413)

        undersized = bytearray(data)
        central_record = undersized.index(b'PK\x01\x02')
        undersized[central_record + 24:central_record + 28] = (11).to_bytes(4, 'little')
        (self.ws_a / 'size.zip').write_bytes(undersized)
        status, _, body = self._workspace('raw', 'size.zip')
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)['error']['code'], 'archive_preview_limit')

    def test_container_metadata_and_attachment_preview_use_same_archive_policy(self):
        invalid_book = _make_zip_bytes({
            'META-INF/container.xml': b'<container><rootfile full-path="../content.opf"/></container>',
        })
        (self.ws_a / 'invalid.epub').write_bytes(invalid_book)
        (self.ws_a / 'doctype.docx').write_bytes(_make_zip_bytes({
            'word/document.xml': b'<!DOCTYPE document><document/>',
        }))
        self.assertEqual(self._workspace('raw', 'invalid.epub')[0], 422)
        self.assertEqual(self._workspace('meta', 'doctype.docx')[0], 422)
        valid_book = _make_epub_bytes()

        class Materials:
            def call(self, operation, payload, auth):
                if operation != 'original' or set(payload) != {'session_id', 'request_key'}:
                    raise AssertionError('Unexpected host call')
                data = valid_book if payload['request_key'] == 'valid-book' else invalid_book
                return {
                    'material_ref': {'original_name': 'book.epub', 'mime': 'application/epub+zip'},
                    'content_base64': base64.b64encode(data).decode(), 'bytes': len(data),
                }

        self.app.services['attachments'] = Materials()
        original_url = '/api/features/attachments/original?session_id=sess-a&request_key=book'
        status, _, original = self._get(original_url)
        self.assertEqual(status, 200)
        status, _, checked = self._get(original_url + '&preview=1')
        self.assertEqual(status, 200)
        checked = json.loads(checked)
        self.assertEqual(checked.pop('preview_error'), 'unsafe_archive_member')
        self.assertEqual(checked, json.loads(original))
        self.assertEqual(self._get(original_url + '&preview=0')[0], 400)
        self.assertEqual(self._get(original_url + '&preview=1', auth='owner-b')[0], 403)
        status, _, checked = self._get(original_url.replace('key=book', 'key=valid-book') + '&preview=1')
        self.assertEqual(status, 200)
        self.assertIsNone(json.loads(checked)['preview_error'])


if __name__ == '__main__':
    unittest.main()
