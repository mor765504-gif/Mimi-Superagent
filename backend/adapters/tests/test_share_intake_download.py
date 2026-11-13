"""Snapshot storage, GC and the signed download endpoint."""
import os
import io
import shutil
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from adapters.share_intake import download_server, signer
from adapters.share_intake.cache import SNAPSHOT_TTL, SnapshotMissing, SnapshotStore
from adapters.share_intake.delivery_recovery import ReleaseBinding, snapshot_material

NOW = datetime(2026, 9, 23, 4, 0, tzinfo=timezone.utc)
SECRET = bytes(range(32))


class DownloadAuthority:
    """Explicit current host fixture. Signing a locator does not grant access."""
    def __init__(self, binding):
        self.binding = binding

    def authorize(self, binding):
        return binding == self.binding


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = SnapshotStore(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def make(self, at=NOW, body="# t\n".encode()):
        return self.store.create(body, {"title": "t", "display_filename": "t.md"}, at)

    def test_private_permissions_and_random_ids(self):
        meta = self.make()
        path = self.tmp / "snapshots" / meta["snapshot_id"]
        self.assertRegex(meta["snapshot_id"], r"^si_[0-9a-f]{16}$")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.tmp / "snapshots").st_mode), 0o700)
        for name in ("conversation.md", "meta.json"):
            self.assertEqual(stat.S_IMODE(os.stat(path / name).st_mode), 0o600)
        self.assertNotEqual(meta["snapshot_id"], self.make()["snapshot_id"])

    def test_bytes_are_checked_against_their_hash(self):
        meta = self.make()
        data, _ = self.store.markdown(meta["snapshot_id"])
        self.assertEqual(data, b"# t\n")
        (self.tmp / "snapshots" / meta["snapshot_id"] / "conversation.md").write_bytes(b"# changed\n")
        with self.assertRaises(SnapshotMissing):
            self.store.markdown(meta["snapshot_id"])

    def test_path_like_ids_are_never_used(self):
        for bad in ("../../etc", "si_../x", "", None, "si_0123456789ABCDEF"):
            with self.assertRaises(SnapshotMissing):
                self.store.markdown(bad)

    def test_gc_after_24_hours_only(self):
        old, young = self.make(NOW - SNAPSHOT_TTL - timedelta(minutes=1)), self.make(NOW - timedelta(hours=23))
        stray = self.tmp / "snapshots" / "si_ffffffffffffffff"
        stray.mkdir()
        os.utime(stray, (0, 0))  # no meta.json: judged by mtime
        self.assertEqual(self.store.gc(NOW, revocation_query=lambda sid, material_ref=None: False), (2, []))
        self.assertFalse(self.store.exists(old["snapshot_id"]))
        self.assertTrue(self.store.exists(young["snapshot_id"]))


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = SnapshotStore(self.tmp)
        self.meta = self.store.create("# 对话\n".encode(), {"title": "对话", "display_filename": "对话.md"}, NOW)
        self.sid = self.meta["snapshot_id"]
        self.binding = ReleaseBinding(material_ref=snapshot_material(self.meta), principal='fixture-owner',
            operation='download', epoch='fixture-current-epoch', snapshot_id=self.sid,
            content_sha256=self.meta['content_sha256'])
        self.authority = DownloadAuthority(self.binding)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def get(self, path, at=NOW):
        return download_server.download_response(self.store, SECRET, path, at)

    def get_guarded(self, path, at=NOW):
        return download_server.download_response_guarded(self.store, SECRET, path, at,
            binding=self.binding, authority=self.authority)

    def link(self, sid=None, at=NOW):
        url, _ = signer.download_url("https://h.example", SECRET, sid or self.sid, at)
        return url[len("https://h.example"):]

    def test_signed_link_serves_the_markdown_as_an_attachment(self):
        status, headers, body = self.get(self.link())
        self.assertEqual((status, body), (200, "# 对话\n".encode()))
        self.assertEqual(headers["Content-Type"], "text/markdown; charset=utf-8")
        self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))
        self.assertIn("filename*=UTF-8''%E5%AF%B9%E8%AF%9D.md", headers["Content-Disposition"])

    def test_expired_forbidden_missing(self):
        self.assertEqual(self.get(self.link(), NOW + timedelta(minutes=61))[0], 410)
        good = self.link()
        self.assertEqual(self.get(good[:-1] + ("0" if good[-1] != "0" else "1"))[0], 403)  # wrong signature
        self.assertEqual(self.get(good.split("?")[0])[0], 403)  # unsigned
        exp_changed = good.replace("exp=", "exp=9")
        self.assertEqual(self.get(exp_changed)[0], 403)  # a later expiry is not accepted
        other = "si_" + "0" * 16
        tampered = good.replace(self.sid, other)
        self.assertEqual(self.get(tampered)[0], 403)  # a signature does not carry over to another id
        self.assertEqual(self.get(self.link(other))[0], 404)  # properly signed, no such snapshot

    def test_paths_outside_the_endpoint(self):
        for path in ("/share-intake/download/../../etc/passwd", "/share-intake/download/", "/share-intake/",
                     "/share-intake/download/%s/../meta.json" % self.sid, "/etc/passwd",
                     "/share-intake/download/si_zz"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_signature_alone_duplicate_fields_and_expired_snapshot_refuse(self):
        self.assertEqual(download_server.download_response_guarded(self.store, SECRET, self.link(), NOW, binding=None, authority=None)[0], 403)
        for field in ('exp', 'sig'):
            self.assertEqual(self.get_guarded(self.link() + '&' + field + '=other')[0], 403)
        later = NOW + SNAPSHOT_TTL + timedelta(minutes=1)
        self.assertEqual(self.get_guarded(self.link(at=later), later)[0], 410)

    def test_missing_or_failed_http_context_is_closed(self):
        for context in (lambda handler: (None, None), lambda handler: None,
                lambda handler: (self.binding, None), lambda handler: (None, self.authority),
                lambda handler: (_ for _ in ()).throw(OSError('host unavailable'))):
            response = self.memory_http('GET', self.link(), context=context)
            self.assertIn(b' 403 ', response.split(b'\r\n', 1)[0])
            self.assertTrue(response.endswith(b'forbidden\n'))

    def test_guarded_payload_errors_return_http_denial_without_legacy_fallback(self):
        context = lambda handler: (self.binding, self.authority)
        for error, status, body in ((RuntimeError('store unavailable'), 404, b'not found\n'),
                (PermissionError('read denied'), 403, b'forbidden\n')):
            with self.subTest(error=type(error).__name__):
                with patch.object(self.store, 'payload', side_effect=error) as payload, \
                        patch.object(download_server, 'download_response',
                            side_effect=AssertionError('legacy fallback forbidden')) as legacy:
                    response = self.memory_http('GET', self.link(), context=context)
                self.assertIn((' %s ' % status).encode(), response.split(b'\r\n', 1)[0])
                self.assertTrue(response.endswith(body))
                self.assertNotIn('# 对话\n'.encode(), response)
                payload.assert_called_once_with(self.sid)
                legacy.assert_not_called()

    def test_legacy_response_cases_do_not_enter_guarded_path(self):
        path = self.link()
        with patch.object(download_server, 'download_response_guarded',
                side_effect=AssertionError('legacy cases must exercise download_response')), \
                patch.object(download_server, 'download_response',
                    wraps=download_server.download_response) as legacy:
            self.assertEqual(self.get(path)[0], 200)
        legacy.assert_called_once_with(self.store, SECRET, path, NOW)

    def test_legacy_download_without_context_keeps_baseline_200(self):
        status, headers, body = download_server.download_response(self.store, SECRET, self.link(), NOW)
        self.assertEqual((status, body), (200, '# 对话\n'.encode()))
        self.assertEqual(headers['Content-Type'], 'text/markdown; charset=utf-8')
        response = self.memory_http('GET', self.link(), context=None)
        self.assertIn(b' 200 ', response.split(b'\r\n', 1)[0])
        self.assertTrue(response.endswith(body))

    def memory_http(self, method, path, *, context):
        """Actual handler/framing on an in-memory connection; no TCP claim."""
        class Connection:
            def settimeout(self, timeout):
                self.timeout = timeout

            def __init__(self):
                self.output = io.BytesIO()
            def makefile(self, *a, **k):
                return io.BytesIO((method+' '+path+' HTTP/1.0\r\nHost: fixture.invalid\r\n\r\n').encode())
            def sendall(self, value): self.output.write(value)
        connection = Connection()
        handler = download_server.make_http_handler(self.store, SECRET, now=lambda: NOW,
            download_context=context)
        handler(connection, ('127.0.0.1', 1234), object())
        return connection.output.getvalue()

    def test_http_handler_memory_request_preserves_get_post_and_current_context(self):
        context = lambda handler: (self.binding, self.authority)
        response = self.memory_http('GET', self.link(), context=context)
        self.assertIn(b' 200 ', response.split(b'\r\n', 1)[0])
        self.assertTrue(response.endswith('# 对话\n'.encode()))
        self.assertIn(b'Cache-Control: no-store', response)
        self.assertIn(b' 405 ', self.memory_http('POST', self.link(), context=context).split(b'\r\n', 1)[0])
        self.assertIn(b' 404 ', self.memory_http('GET', '/', context=context).split(b'\r\n', 1)[0])

    def test_http_server_only_answers_get(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), download_server.make_http_handler(
            self.store, SECRET, now=lambda: NOW,
            download_context=lambda handler: (self.binding, self.authority)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            conn = HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            conn.request("GET", self.link())
            resp = conn.getresponse()
            self.assertEqual((resp.status, resp.read()), (200, "# 对话\n".encode()))
            conn.request("POST", self.link(), body=b"x")
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 405)
            conn.request("GET", "/")
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 404)
        finally:
            conn.close()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
