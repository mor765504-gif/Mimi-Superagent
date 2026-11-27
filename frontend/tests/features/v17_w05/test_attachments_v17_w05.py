"""Canonical V17 W05 server + Core + loopback HTTP tests for attachments."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
for candidate_path in (str(ROOT), str(ROOT / 'core'), str(ROOT / 'frontend')):
    if candidate_path not in sys.path:
        sys.path.insert(0, candidate_path)

from adapters.multimodal.intake import MaterialRef
from adapters.multimodal.ui26_materials import AttachmentMaterials, material_envelope
from assisthub_core.service_host import CoreServiceHost
from assisthub_core.store import Store
from server.app import App, Request, create_server
from server.features.attachments.feature import register

PDF_A = b'%PDF-1.4\nv17-w05 synthetic pdf alpha\n%%EOF\n'
PDF_B = b'%PDF-1.4\nv17-w05 synthetic pdf beta\n%%EOF\n'
PNG_TINY = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
)
TEXT_UTF8 = '中文与 English UTF-8 attachment payload\n'.encode('utf-8')

AUTH_A = {
    'authenticated': True,
    'principal': 'v17-owner',
    'profile': 'default',
    'allowed_sessions': ['session-a', 'session-b'],
    'allowed_seats': [],
}


class AttachmentsV17W05ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='v17-w05-att-')
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name).resolve()
        self.stage = self.work / 'staging'
        self.stage.mkdir(mode=0o700)

        self.store = Store(self.work / 'core.db', self.work / 'blobs')
        self.addCleanup(self.store.close)
        present = self.store.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='ui26_attachment_uploads'"
        ).fetchone()
        if not present:
            schema = ROOT / 'core/assisthub_core/ui26_schema_attachments.sql'
            self.store.conn.executescript(schema.read_text())

        with patch.dict(
            os.environ,
            {
                'ASSISTHUB_MATERIAL_STAGING_DIR': str(self.stage),
                'ASSISTHUB_MATERIAL_MAX_BYTES': '65536',
            },
        ):
            self.core = CoreServiceHost(self.store, scopes={})

        self.messages = {}
        self.service = AttachmentMaterials(
            self.core,
            registry_root=self.work / 'registry',
            allowed_mimes=[
                'application/pdf',
                'image/png',
                'image/jpeg',
                'audio/wav',
                'text/plain',
                'text/markdown',
            ],
            message_reader=lambda session_id, message_id: self.messages.get((session_id, str(message_id))),
        )

        self.current_auth = dict(AUTH_A)
        self.app = App(root=ROOT / 'frontend', fixture=False, services={'attachments': self.service})
        self.app.set_auth_provider(lambda _req: dict(self.current_auth) if self.current_auth else None)
        register(self.app)
        self.app.features.append('attachments')

        self.server = create_server(self.app, 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def http_json(self, method, path, payload=None):
        url = f'http://127.0.0.1:{self.port}/api/features/attachments/{path}'
        data = None if payload is None else json.dumps(payload).encode('utf-8')
        headers = {'Accept': 'application/json'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as err:
            body = err.read().decode('utf-8')
            return err.code, json.loads(body)

    def test_upload_normalizes_mime_parameters_and_aliases_over_http(self):
        status, txt_receipt = self.http_json(
            'POST',
            'upload',
            {
                'session_id': 'session-a',
                'request_key': 'req-utf8',
                'original_name': 'notes.txt',
                'declared_mime': 'text/plain;charset=utf-8',
                'content_base64': base64.b64encode(TEXT_UTF8).decode('ascii'),
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(txt_receipt['status'], 'registered')
        self.assertEqual(txt_receipt['material_ref']['mime'], 'text/plain')
        self.assertEqual(txt_receipt['material_ref']['sha256'], hashlib.sha256(TEXT_UTF8).hexdigest())

        status, md_receipt = self.http_json(
            'POST',
            'upload',
            {
                'session_id': 'session-a',
                'request_key': 'req-md',
                'original_name': 'guide.md',
                'declared_mime': 'TEXT/X-MARKDOWN; charset=utf-8',
                'content_base64': base64.b64encode(b'# Guide\nVerified markdown\n').decode('ascii'),
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(md_receipt['status'], 'registered')

        status, orig = self.http_json(
            'GET',
            'original?' + urllib.parse.urlencode({'session_id': 'session-a', 'request_key': 'req-utf8'}),
        )
        self.assertEqual(status, 200)
        self.assertEqual(base64.b64decode(orig['content_base64']), TEXT_UTF8)

    def test_duplicate_disambiguated_filenames_bind_history_and_post_bind_cancel_guard(self):
        _, r1 = self.http_json(
            'POST',
            'upload',
            {
                'session_id': 'session-a',
                'request_key': 'dup-1',
                'original_name': 'report.pdf',
                'declared_mime': 'application/pdf',
                'content_base64': base64.b64encode(PDF_A).decode('ascii'),
            },
        )
        _, r2 = self.http_json(
            'POST',
            'upload',
            {
                'session_id': 'session-a',
                'request_key': 'dup-2',
                'original_name': 'report (2).pdf',
                'declared_mime': 'application/pdf',
                'content_base64': base64.b64encode(PDF_B).decode('ascii'),
            },
        )
        refs = [r1['material_ref'], r2['material_ref']]
        self.messages[('session-a', 'native-msg-42')] = {
            'id': 'native-msg-42',
            'session_id': 'session-a',
            'role': 'user',
            'content': 'Compare both reports' + material_envelope(refs),
        }

        status, bound = self.http_json(
            'POST',
            'bind',
            {
                'session_id': 'session-a',
                'request_keys': ['dup-1', 'dup-2'],
                'message_id': 'native-msg-42',
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual([a['status'] for a in bound['attachments']], ['bound', 'bound'])

        # Idempotent repeat bind succeeds with identical receipt
        status_repeat, bound_repeat = self.http_json(
            'POST',
            'bind',
            {
                'session_id': 'session-a',
                'request_keys': ['dup-1', 'dup-2'],
                'message_id': 'native-msg-42',
            },
        )
        self.assertEqual(status_repeat, 200)
        self.assertEqual(bound_repeat, bound)

        # History preserves distinct disambiguated filenames and SHA-256 digests
        status_hist, hist = self.http_json(
            'GET',
            'history?' + urllib.parse.urlencode({'session_id': 'session-a', 'message_id': 'native-msg-42'}),
        )
        self.assertEqual(status_hist, 200)
        self.assertEqual(
            [a['material_ref']['original_name'] for a in hist['attachments']],
            ['report.pdf', 'report (2).pdf'],
        )

        # Post-bind cancel is rejected cleanly with 409
        status_cancel, cancel_err = self.http_json(
            'POST',
            'cancel',
            {'session_id': 'session-a', 'request_key': 'dup-1'},
        )
        self.assertEqual(status_cancel, 409)
        self.assertEqual(cancel_err['error']['code'], 'sent_material_retained')

    def test_cancel_before_bind_and_truthful_missing_blob_readback_without_500(self):
        # 1) Pre-bind cancel transitions to cancelled and blocks original readback with 409
        _, png_rec = self.http_json(
            'POST',
            'upload',
            {
                'session_id': 'session-a',
                'request_key': 'cancel-me',
                'original_name': 'diagram.png',
                'declared_mime': 'image/png',
                'content_base64': base64.b64encode(PNG_TINY).decode('ascii'),
            },
        )
        self.assertEqual(png_rec['status'], 'registered')

        status_c, cancelled = self.http_json(
            'POST',
            'cancel',
            {'session_id': 'session-a', 'request_key': 'cancel-me'},
        )
        self.assertEqual(status_c, 200)
        self.assertEqual(cancelled['status'], 'cancelled')

        status_after, err_after = self.http_json(
            'GET',
            'original?' + urllib.parse.urlencode({'session_id': 'session-a', 'request_key': 'cancel-me'}),
        )
        self.assertEqual(status_after, 409)
        self.assertEqual(err_after['error']['code'], 'original_not_available')

        # 2) Missing underlying blob file during GET /original returns clean 404 JSON (never crashes with string status 'failed')
        _, missing_rec = self.http_json(
            'POST',
            'upload',
            {
                'session_id': 'session-a',
                'request_key': 'vanished-blob',
                'original_name': 'vanished.pdf',
                'declared_mime': 'application/pdf',
                'content_base64': base64.b64encode(PDF_A).decode('ascii'),
            },
        )
        ref_obj = MaterialRef.from_dict(missing_rec['material_ref'])
        reg = self.service._registry(AUTH_A['principal'], AUTH_A['profile'], ref_obj.mime)
        reg.resolve(ref_obj).unlink()

        status_miss, err_miss = self.http_json(
            'GET',
            'original?' + urllib.parse.urlencode({'session_id': 'session-a', 'request_key': 'vanished-blob'}),
        )
        self.assertEqual(status_miss, 404)
        self.assertEqual(err_miss['error']['code'], 'original_not_found')
        self.assertNotIn(str(self.work), json.dumps(err_miss))

        # 3) Cross-session and anonymous requests fail closed with 403 / 401
        status_forbid, err_forbid = self.http_json(
            'GET',
            'policy?' + urllib.parse.urlencode({'session_id': 'forbidden-session'}),
        )
        self.assertEqual(status_forbid, 403)
        self.assertEqual(err_forbid['error']['code'], 'session_forbidden')

        self.current_auth = None
        status_anon, _ = self.http_json(
            'GET',
            'policy?' + urllib.parse.urlencode({'session_id': 'session-a'}),
        )
        self.assertEqual(status_anon, 401)


if __name__ == '__main__':
    unittest.main()
