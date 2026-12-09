"""Tests for adapters.drain: fake Core socket server (this module's own,
speaking core_protocol's wire format via core_protocol.encode/make_response)
-- never a shared DB, never assisthub_core's real store."""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from adapters.drain import backoff, daemon
from assisthub_core import contracts
from assisthub_core import core_protocol as p

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = "2026-09-22T08:00:00+00:00"


def make_env(source, n):
    return contracts.make_envelope(source, "id-%d" % n, "message", {"i": n}, NOW)


def _receipt(env, status="accepted"):
    return {"receipt_id": "r-" + env["idempotency_key"], "idempotency_key": env["idempotency_key"],
            "status": status, "content_hash": env["content_hash"], "recorded_at": NOW, "detail": None}


class FakeCoreServer:
    """Threaded AF_UNIX server for tests. `handler(req_dict) -> resp_dict`
    (build resp with core_protocol.make_response). Not assisthub_core code."""

    def __init__(self, handler):
        self.dir = tempfile.mkdtemp(dir="/tmp")
        self.path = os.path.join(self.dir, "core.sock")
        self.handler = handler
        self._srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._srv.bind(self.path)
        self._srv.listen(8)
        self._srv.settimeout(0.2)
        self._stop = False
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def _accept_loop(self):
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            f = conn.makefile("rb")
            while True:
                line = f.readline()
                if not line:
                    return
                req = json.loads(line)
                resp = self.handler(req)
                conn.sendall(p.encode(resp))

    def close(self):
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass
        self._thread.join(timeout=2)
        shutil.rmtree(self.dir, ignore_errors=True)


def always_accept(req):
    if req["op"] == "ping":
        return p.make_response(req["id"], {"schema_version": 1})
    if req["op"] == "report_health":
        return p.make_response(req["id"], {"updated": len(req["args"]["observations"])})
    env = req["args"]["envelope"]
    return p.make_response(req["id"], _receipt(env))


def always_reject(req):
    if req["op"] == "ping":
        return p.make_response(req["id"], {"schema_version": 1})
    if req["op"] == "report_health":
        return p.make_response(req["id"], {"updated": len(req["args"]["observations"])})
    env = req["args"]["envelope"]
    return p.make_response(req["id"], _receipt(env, status="rejected"))


def fail_after(n):
    """ping always ok; ingest accepts the first n calls, then INTERNAL forever."""
    count = {"i": 0}

    def handler(req):
        if req["op"] == "ping":
            return p.make_response(req["id"], {"schema_version": 1})
        if req["op"] == "report_health":
            return p.make_response(req["id"], {"updated": len(req["args"]["observations"])})
        count["i"] += 1
        if count["i"] > n:
            return p.make_response(req["id"], error_code="INTERNAL", message="boom")
        env = req["args"]["envelope"]
        return p.make_response(req["id"], _receipt(env))
    return handler


class DrainCoreDownTest(unittest.TestCase):
    def test_files_retained_and_status_reports_unreachable(self):
        root = tempfile.mkdtemp()
        dead_socket = os.path.join(tempfile.mkdtemp(dir="/tmp"), "core.sock")  # nothing listening
        spool = daemon.FileSpool(root, "moodle")
        spool.append(make_env("moodle", 1))

        code = daemon.run_daemon(root, dead_socket, once=True)

        self.assertEqual(code, 2)
        self.assertEqual(daemon.FileSpool(root, "moodle").status()["queued"], 1)
        status = json.loads((Path(root) / "drain_status.json").read_text("utf-8"))
        self.assertFalse(status["core_reachable"])
        self.assertEqual(status["sources"]["moodle"]["queued"], 1)


class DrainCoreUpTest(unittest.TestCase):
    def test_drains_two_sources_oldest_first(self):
        root = tempfile.mkdtemp()
        srv = FakeCoreServer(always_accept)
        try:
            m = daemon.FileSpool(root, "moodle")
            w = daemon.FileSpool(root, "whatsapp")
            for i in range(2):
                m.append(make_env("moodle", i))
                w.append(make_env("whatsapp", i))

            code = daemon.run_daemon(root, srv.path, once=True)

            self.assertEqual(code, 0)
            self.assertEqual(daemon.FileSpool(root, "moodle").status()["queued"], 0)
            self.assertEqual(daemon.FileSpool(root, "whatsapp").status()["queued"], 0)
            status = json.loads((Path(root) / "drain_status.json").read_text("utf-8"))
            self.assertTrue(status["core_reachable"])
            self.assertIsNotNone(status["sources"]["moodle"]["last_success_at"])
            self.assertIsNotNone(status["sources"]["whatsapp"]["last_success_at"])
        finally:
            srv.close()


class DrainCoreErrorMidBatchTest(unittest.TestCase):
    def test_stops_cycle_later_files_untouched(self):
        root = tempfile.mkdtemp()
        srv = FakeCoreServer(fail_after(1))  # accepts exactly 1 ingest, then INTERNAL
        try:
            m = daemon.FileSpool(root, "moodle")
            for i in range(3):
                m.append(make_env("moodle", i))
            w = daemon.FileSpool(root, "whatsapp")
            w.append(make_env("whatsapp", 0))

            code = daemon.run_daemon(root, srv.path, once=True)

            self.assertEqual(code, 2)
            # file 0 accepted and released; files 1,2 left untouched by the error
            self.assertEqual(daemon.FileSpool(root, "moodle").status()["queued"], 2)
            # whatsapp comes after moodle alphabetically -> never attempted
            self.assertEqual(daemon.FileSpool(root, "whatsapp").status()["queued"], 1)
        finally:
            srv.close()


class DrainRejectedTest(unittest.TestCase):
    def test_rejected_goes_to_dead_letter(self):
        root = tempfile.mkdtemp()
        srv = FakeCoreServer(always_reject)
        try:
            a = daemon.FileSpool(root, "attendance")
            a.append(make_env("attendance", 0))

            code = daemon.run_daemon(root, srv.path, once=True)

            self.assertEqual(code, 0)
            st = daemon.FileSpool(root, "attendance").status()
            self.assertEqual(st["queued"], 0)
            self.assertEqual(st["dead_letter"], 1)
        finally:
            srv.close()


class BackoffTest(unittest.TestCase):
    def test_grows_then_caps_and_resets(self):
        rng = lambda: 1.0  # full jitter, deterministic maximum
        seq = [backoff.compute_backoff(a, base=1.0, cap=10.0, rng=rng) for a in range(6)]
        self.assertEqual(seq, [1.0, 2.0, 4.0, 8.0, 10.0, 10.0])
        # a "reset" (caller goes back to attempt=0 after a successful cycle)
        # reproduces the very first value -- backoff is pure, no hidden state.
        self.assertEqual(backoff.compute_backoff(0, base=1.0, cap=10.0, rng=rng), seq[0])


class LockTest(unittest.TestCase):
    def test_second_drainer_refused_by_lock(self):
        root = tempfile.mkdtemp()
        first = daemon.acquire_lock(root)
        try:
            with self.assertRaises(daemon.DrainLockHeld):
                daemon.acquire_lock(root)
        finally:
            first.close()


class SigtermTest(unittest.TestCase):
    def test_sigterm_exits_cleanly_with_valid_status(self):
        root = tempfile.mkdtemp()
        dead_socket = os.path.join(tempfile.mkdtemp(dir="/tmp"), "core.sock")
        env = dict(os.environ)
        env["ASSISTHUB_SPOOL_DIR"] = root
        env["ASSISTHUB_CORE_SOCKET"] = dead_socket
        env["PYTHONPATH"] = "core:."
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        status_path = Path(root) / "drain_status.json"
        deadline = time.monotonic() + 5
        proc = subprocess.Popen(
            [sys.executable, "-m", "adapters.drain", "--poll-interval", "30", "--backoff-cap", "1"],
            cwd=str(REPO_ROOT), env=env)
        try:
            while True:
                startup_code = proc.poll()
                self.assertIsNone(
                    startup_code,
                    "drainer exited before status readiness: returncode=%r" % startup_code)
                remaining = deadline - time.monotonic()
                self.assertGreater(
                    remaining, 0,
                    "drainer did not publish valid status before deadline; returncode=%r" % proc.poll())
                if status_path.exists():
                    ready_status = json.loads(status_path.read_text("utf-8"))
                    self.assertIn("core_reachable", ready_status)
                    self.assertIn("last_cycle_at", ready_status)
                    break
                time.sleep(min(0.01, remaining))
            self.assertGreater(
                deadline - time.monotonic(), 0,
                "status readiness consumed the shutdown deadline")
            proc.send_signal(signal.SIGTERM)
            code = proc.wait(timeout=max(0, deadline - time.monotonic()))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        self.assertEqual(code, 0)
        self.assertTrue(status_path.exists())
        status = json.loads(status_path.read_text("utf-8"))
        self.assertIn("core_reachable", status)
        self.assertIn("last_cycle_at", status)


class HealthRuleTest(unittest.TestCase):
    def test_dead_letter_wins(self):
        status = {"queued": 0, "dead_letter": 1, "oldest_age_s": None, "last_error": None}
        self.assertEqual(daemon.compute_source_health(status), ("degraded", "dead_letter"))

    def test_backlog(self):
        status = {"queued": 3, "dead_letter": 0, "oldest_age_s": 601.0, "last_error": None}
        self.assertEqual(daemon.compute_source_health(status), ("degraded", "backlog"))

    def test_backlog_boundary_not_degraded(self):
        status = {"queued": 3, "dead_letter": 0, "oldest_age_s": 600.0, "last_error": None}
        self.assertEqual(daemon.compute_source_health(status), ("healthy", "ok"))

    def test_drain_error_requires_queued(self):
        status = {"queued": 1, "dead_letter": 0, "oldest_age_s": None, "last_error": "boom"}
        self.assertEqual(daemon.compute_source_health(status), ("degraded", "drain_error"))

    def test_drain_error_ignored_when_nothing_queued(self):
        status = {"queued": 0, "dead_letter": 0, "oldest_age_s": None, "last_error": "boom"}
        self.assertEqual(daemon.compute_source_health(status), ("healthy", "ok"))

    def test_healthy(self):
        status = {"queued": 0, "dead_letter": 0, "oldest_age_s": None, "last_error": None}
        self.assertEqual(daemon.compute_source_health(status), ("healthy", "ok"))

    def test_precedence_dead_letter_over_backlog(self):
        status = {"queued": 5, "dead_letter": 2, "oldest_age_s": 9999.0, "last_error": "boom"}
        self.assertEqual(daemon.compute_source_health(status), ("degraded", "dead_letter"))


class BuildHealthObservationsTest(unittest.TestCase):
    def test_one_per_source_plus_drain_totals(self):
        per_source = {
            "moodle": {"queued": 0, "dead_letter": 1, "oldest_age_s": None, "last_error": None,
                       "last_success_at": None},
            "whatsapp": {"queued": 0, "dead_letter": 0, "oldest_age_s": None, "last_error": None,
                         "last_success_at": NOW},
        }
        observations = daemon.build_health_observations(per_source, NOW)
        by_id = {o["component_id"]: o for o in observations}
        self.assertEqual(set(by_id), {"spool:moodle", "spool:whatsapp", "drain"})
        self.assertEqual(by_id["spool:moodle"]["health"], "degraded")
        self.assertEqual(by_id["spool:moodle"]["source"], "moodle")
        self.assertEqual(by_id["spool:whatsapp"]["health"], "healthy")
        self.assertEqual(by_id["drain"]["source"], None)
        self.assertEqual(by_id["drain"]["health"], "healthy")
        for o in observations:
            contracts.validate_health_observation(o)


class DrainReportsHealthTest(unittest.TestCase):
    def test_reports_after_cycle_to_fake_core(self):
        root = tempfile.mkdtemp()
        reported = []

        def handler(req):
            if req["op"] == "ping":
                return p.make_response(req["id"], {"schema_version": 1})
            if req["op"] == "report_health":
                reported.append(req["args"]["observations"])
                return p.make_response(req["id"], {"updated": len(req["args"]["observations"])})
            env = req["args"]["envelope"]
            return p.make_response(req["id"], _receipt(env))

        srv = FakeCoreServer(handler)
        try:
            m = daemon.FileSpool(root, "moodle")
            m.append(make_env("moodle", 0))

            code = daemon.run_daemon(root, srv.path, once=True)

            self.assertEqual(code, 0)
            self.assertEqual(len(reported), 1)
            component_ids = {o["component_id"] for o in reported[0]}
            self.assertIn("spool:moodle", component_ids)
            self.assertIn("drain", component_ids)
        finally:
            srv.close()

    def test_still_drains_when_report_health_errors(self):
        root = tempfile.mkdtemp()

        def handler(req):
            if req["op"] == "ping":
                return p.make_response(req["id"], {"schema_version": 1})
            if req["op"] == "report_health":
                return p.make_response(req["id"], error_code="INTERNAL", message="boom")
            env = req["args"]["envelope"]
            return p.make_response(req["id"], _receipt(env))

        srv = FakeCoreServer(handler)
        try:
            m = daemon.FileSpool(root, "moodle")
            m.append(make_env("moodle", 0))

            code = daemon.run_daemon(root, srv.path, once=True)

            self.assertEqual(code, 0)
            self.assertEqual(daemon.FileSpool(root, "moodle").status()["queued"], 0)
            status = json.loads((Path(root) / "drain_status.json").read_text("utf-8"))
            self.assertTrue(status["core_reachable"])
        finally:
            srv.close()

    def test_not_reported_when_core_unreachable(self):
        root = tempfile.mkdtemp()
        dead_socket = os.path.join(tempfile.mkdtemp(dir="/tmp"), "core.sock")
        spool = daemon.FileSpool(root, "moodle")
        spool.append(make_env("moodle", 1))

        code = daemon.run_daemon(root, dead_socket, once=True)

        self.assertEqual(code, 2)
        self.assertEqual(daemon.FileSpool(root, "moodle").status()["queued"], 1)


class UnknownSourceDirTest(unittest.TestCase):
    def test_unknown_source_dir_ignored(self):
        root = tempfile.mkdtemp()
        bogus = Path(root) / "not_a_real_source"
        bogus.mkdir(parents=True)
        (bogus / "file.txt").write_text("hello")

        self.assertNotIn("not_a_real_source", daemon.discover_sources(root))

        srv = FakeCoreServer(always_accept)
        try:
            code = daemon.run_daemon(root, srv.path, once=True)
            self.assertEqual(code, 0)
            self.assertEqual((bogus / "file.txt").read_text(), "hello")
            status = json.loads((Path(root) / "drain_status.json").read_text("utf-8"))
            self.assertNotIn("not_a_real_source", status["sources"])
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
