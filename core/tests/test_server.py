"""Tests for the Core socket server, exercised through the real
core_protocol.CoreClient (the wire contract lanes actually use)."""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from assisthub_core import contracts as c
from assisthub_core import core_protocol as p
from assisthub_core import server as srv
from assisthub_core import store as s
from assisthub_core.usage import normalize

NOW = "2026-09-22T08:00:00+00:00"


def _short_tmpdir():
    # macOS AF_UNIX paths are capped at 104 bytes; keep socket dirs short.
    return tempfile.mkdtemp(dir="/tmp")


def _usage(attempt_id="a1"):
    return normalize.from_deepseek_usage(
        {"prompt_tokens": 10, "completion_tokens": 5}, attempt_id=attempt_id,
        subsystem="attendance", requested_model="deepseek-flash", started_at=NOW,
    )


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = _short_tmpdir()
        self.db_path = os.path.join(self.tmp, "core.db")
        self.blob_dir = os.path.join(self.tmp, "blobs")
        self.socket_path = os.path.join(self.tmp, "core.sock")
        self.server = srv.CoreServer(self.db_path, self.blob_dir, self.socket_path)
        self.server.start()
        self.client = p.CoreClient(self.socket_path, timeout=5.0)

    def tearDown(self):
        self.server.stop()


class PingTest(ServerTestCase):
    def test_ping_returns_current_schema_version(self):
        result = self.client.ping()
        self.assertEqual(result["schema_version"], c.SCHEMA_VERSION)
        self.assertEqual(result["contract_version"], c.CONTRACT_VERSION)
        self.assertTrue(result["sqlite_version"])

    def test_socket_is_owner_and_group_only(self):
        import stat
        self.assertEqual(stat.S_IMODE(os.stat(self.socket_path).st_mode), 0o660)


class IngestTest(ServerTestCase):
    def test_ingest_accepted_then_duplicate(self):
        env = c.make_envelope("manual", "srv-1", "note", {"t": "x"}, NOW)
        r1 = self.client.ingest(env)
        self.assertEqual(r1["status"], "accepted")
        r2 = self.client.ingest(env)
        self.assertEqual(r2["status"], "duplicate")

    def test_rejected_envelope_is_ok_true_status_rejected(self):
        env = c.make_envelope("manual", "srv-2", "note", {"t": "x"}, NOW)
        env["payload"] = {"t": "tampered"}
        receipt = self.client.ingest(env)
        self.assertEqual(receipt["status"], "rejected")


class RecordUsageTest(ServerTestCase):
    def test_record_usage_inserted_true_then_false(self):
        usage = _usage("srv-attempt-1")
        first = self.client.record_usage(usage)
        second = self.client.record_usage(usage)
        self.assertTrue(first)
        self.assertFalse(second)


class ReportHealthTest(ServerTestCase):
    def _obs(self, component_id="spool:moodle", health="healthy", observed_at=NOW):
        return dict(component_id=component_id, source="moodle", health=health,
                    reason_code=None, summary=None, observed_at=observed_at)

    def test_roundtrip_then_older_observation_ignored(self):
        updated = self.client.report_health([self._obs()])
        self.assertEqual(updated, 1)

        later = "2026-09-22T09:00:00+00:00"
        updated2 = self.client.report_health([self._obs(health="degraded", observed_at=later)])
        self.assertEqual(updated2, 1)

        earlier = "2026-09-22T07:00:00+00:00"
        updated3 = self.client.report_health([self._obs(health="failed", observed_at=earlier)])
        self.assertEqual(updated3, 0)

        conn = s.open_reader(self.db_path)
        row = conn.execute(
            "SELECT health FROM component_health WHERE component_id='spool:moodle'"
        ).fetchone()
        conn.close()
        self.assertEqual(row["health"], "degraded")

    def test_invalid_observation_is_bad_request(self):
        bad = self._obs(health="green")  # not a HEALTH_VALUES member
        with self.assertRaises(p.CoreError) as cm:
            self.client.call("report_health", {"observations": [bad]})
        self.assertEqual(cm.exception.code, "BAD_REQUEST")

    def test_observations_not_a_list_is_bad_request(self):
        with self.assertRaises(p.CoreError) as cm:
            self.client.call("report_health", {"observations": "nope"})
        self.assertEqual(cm.exception.code, "BAD_REQUEST")


class ToolTest(ServerTestCase):
    def test_unknown_name_is_bad_request(self):
        with self.assertRaises(p.CoreError) as cm:
            self.client.call("tool", {"name": "not_a_real_tool", "args": {}})
        self.assertEqual(cm.exception.code, "BAD_REQUEST")

    def test_registry_stub_is_unavailable_not_implemented(self):
        result = self.client.tool("get_evidence")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["error"], "not_implemented")

    def test_tool_that_raises_is_unavailable_tool_error_not_internal(self):
        def _boom(name, args, ctx):
            raise RuntimeError("boom")

        with mock.patch.object(srv.registry, "call_tool", _boom):
            result = self.client.tool("get_tasks")
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["error"], "tool_error: RuntimeError")

    def test_tool_reader_sees_data_committed_via_ingest(self):
        def _count_events(name, args, ctx):
            conn = ctx.reader()
            try:
                n = conn.execute("SELECT COUNT(*) FROM source_events").fetchone()[0]
            finally:
                conn.close()
            return c.make_tool_response(name, "ok", ctx.now().isoformat(), data={"count": n})

        env = c.make_envelope("manual", "tool-probe-1", "note", {"t": "x"}, NOW)
        self.client.ingest(env)

        with mock.patch.object(srv.registry, "call_tool", _count_events):
            result = self.client.tool("get_tasks")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["count"], 1)


class ErrorTest(ServerTestCase):
    def _raw_socket(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(5.0)
        sock.connect(self.socket_path)
        return sock

    def test_unknown_op(self):
        with self.assertRaises(p.CoreError) as cm:
            self.client.call("not_a_real_op")
        self.assertEqual(cm.exception.code, "UNKNOWN_OP")

    def test_missing_or_invalid_args_are_bad_request(self):
        for op, args in (("ingest", {}), ("record_usage", {"usage": "x"}), ("record_usage", {"usage": {"attempt_id": "a"}})):
            with self.assertRaises(p.CoreError) as cm:
                self.client.call(op, args)
            self.assertEqual(cm.exception.code, "BAD_REQUEST", (op, args))

    def test_bad_json_gets_bad_request_and_connection_stays_usable(self):
        sock = self._raw_socket()
        with sock:
            sock.sendall(b"not json at all\n")
            resp = json.loads(sock.makefile("rb").readline())
            self.assertFalse(resp["ok"])
            self.assertEqual(resp["error"]["code"], "BAD_REQUEST")
            # connection must still be usable for a well-formed request
            req = {"v": p.PROTOCOL_VERSION, "id": "x1", "op": "ping", "args": {}}
            sock.sendall(p.encode(req))
            resp2 = json.loads(sock.makefile("rb").readline())
            self.assertTrue(resp2["ok"])

    def test_oversize_line_gets_bad_request_then_close(self):
        sock = self._raw_socket()
        with sock:
            huge = b"x" * (p.MAX_LINE_BYTES + 100) + b"\n"
            sock.sendall(huge)
            resp = json.loads(sock.makefile("rb").readline())
            self.assertFalse(resp["ok"])
            self.assertEqual(resp["error"]["code"], "BAD_REQUEST")
            # server closed the connection after the oversize line: recv returns EOF
            data = sock.recv(65536)
            self.assertEqual(data, b"")


class ConcurrencyTest(ServerTestCase):
    def test_ten_concurrent_clients_distinct_and_same_envelopes(self):
        errors = []
        results = []
        lock = threading.Lock()
        shared_env = c.make_envelope("manual", "shared-key", "note", {"t": "shared"}, NOW)

        def worker(i):
            try:
                client = p.CoreClient(self.socket_path, timeout=5.0)
                distinct_env = c.make_envelope("manual", "distinct-%d" % i, "note", {"t": i}, NOW)
                r1 = client.ingest(distinct_env)
                r2 = client.ingest(shared_env)
                with lock:
                    results.append((r1["status"], r2["status"]))
            except Exception as exc:  # pragma: no cover - failure path
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 10)
        self.assertTrue(all(status == "accepted" for status, _ in results))
        shared_statuses = [status for _, status in results]
        self.assertEqual(shared_statuses.count("accepted"), 1)
        self.assertEqual(shared_statuses.count("duplicate"), 9)

        st = s.open_reader(self.db_path)
        distinct_count = st.execute(
            "SELECT COUNT(*) FROM source_events WHERE idempotency_key LIKE 'manual:distinct-%'"
        ).fetchone()[0]
        shared_count = st.execute(
            "SELECT COUNT(*) FROM source_events WHERE idempotency_key='manual:shared-key'"
        ).fetchone()[0]
        st.close()
        self.assertEqual(distinct_count, 10)
        self.assertEqual(shared_count, 1)


class SecondServerRefusedTest(unittest.TestCase):
    def test_second_server_same_db_refused(self):
        tmp = _short_tmpdir()
        db_path = os.path.join(tmp, "core.db")
        blob_dir = os.path.join(tmp, "blobs")
        sock1 = os.path.join(tmp, "a.sock")
        sock2 = os.path.join(tmp, "b.sock")
        server1 = srv.CoreServer(db_path, blob_dir, sock1)
        server1.start()
        try:
            with self.assertRaises(s.WriterLockError):
                srv.CoreServer(db_path, blob_dir, sock2)
        finally:
            server1.stop()


class StaleSocketTest(unittest.TestCase):
    def test_stale_socket_file_recovered(self):
        tmp = _short_tmpdir()
        db_path = os.path.join(tmp, "core.db")
        blob_dir = os.path.join(tmp, "blobs")
        socket_path = os.path.join(tmp, "core.sock")

        # Create a stale socket file: bind then close without unlinking.
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(socket_path)
        stale.close()
        self.assertTrue(os.path.exists(socket_path))

        server = srv.CoreServer(db_path, blob_dir, socket_path)
        server.start()
        try:
            client = p.CoreClient(socket_path, timeout=5.0)
            self.assertEqual(client.ping()["schema_version"], c.SCHEMA_VERSION)
        finally:
            server.stop()

    def test_live_socket_refuses_to_start(self):
        tmp = _short_tmpdir()
        socket_path = os.path.join(tmp, "core.sock")
        server1 = srv.CoreServer(os.path.join(tmp, "core1.db"), os.path.join(tmp, "blobs1"), socket_path)
        server1.start()
        try:
            with self.assertRaises(srv.SocketInUseError):
                srv.CoreServer(os.path.join(tmp, "core2.db"), os.path.join(tmp, "blobs2"), socket_path)
        finally:
            server1.stop()


class SigtermTest(unittest.TestCase):
    def test_sigterm_leaves_no_socket_and_releases_lock(self):
        tmp = _short_tmpdir()
        db_path = os.path.join(tmp, "core.db")
        blob_dir = os.path.join(tmp, "blobs")
        socket_path = os.path.join(tmp, "core.sock")

        env = dict(os.environ)
        env["ASSISTHUB_DB_PATH"] = db_path
        env["ASSISTHUB_BLOB_DIR"] = blob_dir
        env["ASSISTHUB_CORE_SOCKET"] = socket_path
        repo_core = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = repo_core + os.pathsep + env.get("PYTHONPATH", "")

        proc = subprocess.Popen(
            [sys.executable, "-m", "assisthub_core.server"],
            env=env, stderr=subprocess.PIPE, stdout=subprocess.PIPE,
        )
        try:
            deadline = time.time() + 10
            while time.time() < deadline and not os.path.exists(socket_path):
                time.sleep(0.05)
            self.assertTrue(os.path.exists(socket_path), "server never created its socket")
            client = p.CoreClient(socket_path, timeout=5.0)
            self.assertEqual(client.ping()["schema_version"], c.SCHEMA_VERSION)

            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            proc.stdout.close()
            proc.stderr.close()

        self.assertFalse(os.path.exists(socket_path), "socket file left behind after SIGTERM")

        # writer lock must be released: a fresh Store can open the same DB
        st = s.Store(db_path, blob_dir)
        st.close()


if __name__ == "__main__":
    unittest.main()
