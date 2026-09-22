import json
import os
import socket
import tempfile
import threading
import unittest

from assisthub_core import core_protocol as p
from assisthub_core import contracts as c


def _one_shot_server(path, reply):
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(path)
    srv.listen(1)

    def run():
        conn, _ = srv.accept()
        with conn:
            req = json.loads(conn.makefile("rb").readline())
            conn.sendall(p.encode(reply(req)))
        srv.close()
    threading.Thread(target=run, daemon=True).start()


class ClientTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "core.sock")

    def test_ingest_roundtrip(self):
        env = c.make_envelope("manual", "1", "note", {"t": "x"}, "2026-09-22T08:00:00+00:00")
        receipt = {"receipt_id": "r1", "idempotency_key": env["idempotency_key"], "status": "accepted",
                   "content_hash": env["content_hash"], "recorded_at": "2026-09-22T08:00:01+00:00", "detail": None}
        _one_shot_server(self.path, lambda req: p.make_response(req["id"], receipt))
        self.assertEqual(p.CoreClient(self.path).ingest(env)["status"], "accepted")

    def test_no_server_is_unavailable(self):
        with self.assertRaises(p.CoreUnavailable):
            p.CoreClient(self.path, timeout=0.5).ping()

    def test_error_response_raises_core_error(self):
        _one_shot_server(self.path, lambda req: p.make_response(req["id"], error_code="INTERNAL", message="boom"))
        with self.assertRaises(p.CoreError) as cm:
            p.CoreClient(self.path).ping()
        self.assertEqual(cm.exception.code, "INTERNAL")


if __name__ == "__main__":
    unittest.main()
