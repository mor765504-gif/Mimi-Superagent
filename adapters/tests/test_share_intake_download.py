"""Snapshot storage, GC and the signed download endpoint."""
import os
import shutil
import stat
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from adapters.share_intake import download_server, signer
from adapters.share_intake.cache import SNAPSHOT_TTL, SnapshotMissing, SnapshotStore

NOW = datetime(2026, 9, 23, 4, 0, tzinfo=timezone.utc)
SECRET = bytes(range(32))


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
        self.assertEqual(self.store.gc(NOW), (2, []))
        self.assertFalse(self.store.exists(old["snapshot_id"]))
        self.assertTrue(self.store.exists(young["snapshot_id"]))


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = SnapshotStore(self.tmp)
        self.meta = self.store.create("# 对话\n".encode(), {"title": "对话", "display_filename": "对话.md"}, NOW)
        self.sid = self.meta["snapshot_id"]

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def get(self, path, at=NOW):
        return download_response(self.store, path, at)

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

    def test_http_server_only_answers_get(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), download_server.make_http_handler(
            self.store, SECRET, now=lambda: NOW))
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
            server.shutdown()
            server.server_close()


def download_response(store, path, now):
    return download_server.download_response(store, SECRET, path, now)


if __name__ == "__main__":
    unittest.main()
