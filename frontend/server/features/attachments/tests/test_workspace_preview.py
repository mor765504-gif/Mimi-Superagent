"""Real HTTP server + MGRS path validation + symlink-escape tests for workspace preview."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request as UrlRequest, urlopen
import zipfile

FRONTEND_DIR = Path(__file__).resolve().parents[4]
if str(FRONTEND_DIR) not in sys.path:
    sys.path.insert(0, str(FRONTEND_DIR))

from server.app import App, create_server
from server.features.attachments.feature import register as register_attachments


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
                return resp.status, dict(resp.headers), resp.read()
        except HTTPError as err:
            return err.code, dict(err.headers), err.read()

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
        self.assertTrue(hdrs.get('X-Mimi-Resource-Version'))
        self.assertTrue(hdrs.get('X-Mimi-Resource-SHA256'))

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


if __name__ == '__main__':
    unittest.main()
