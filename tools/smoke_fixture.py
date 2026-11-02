#!/usr/bin/env python3
"""Exercise the real local launcher and HTTP boundary using disposable fixtures."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    for port in range(18260, 18270):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                pass
    raise RuntimeError("No free UI26 loopback port (18260-18269)")


def main():
    port = free_port()
    base = "http://127.0.0.1:" + str(port)
    opener = build_opener(ProxyHandler({}))

    def request(path, headers=None):
        try:
            with opener.open(Request(base + path, headers=headers or {}), timeout=3) as response:
                return response.status, response.read()
        except HTTPError as error:
            return error.code, error.read()

    with tempfile.TemporaryDirectory(prefix="mimi-smoke-", dir=Path("/tmp").resolve()) as tmp:
        state = Path(tmp) / "state"
        with (Path(tmp) / "host.log").open("w+") as log:
            process = subprocess.Popen([sys.executable, str(ROOT / "tools/superagent.py"),
                "fixture", "--python", sys.executable, "--state-root", str(state),
                "--port", str(port)], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True)
            try:
                deadline = time.monotonic() + 40
                while True:
                    if process.poll() is not None:
                        raise RuntimeError("Fixture exited during startup")
                    try:
                        status, body = request("/api/health")
                        if status == 200:
                            break
                    except OSError:
                        pass
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Fixture readiness timed out")
                    time.sleep(0.2)
                health = json.loads(body)
                assert health["host"] == "ready" and health["backends"] == "not_probed", health
                assert {"enterprise_finance", "preferences", "mimi_memory", "target_role"}.issubset(health["features"]), health
                status, page = request("/")
                assert status == 200 and b"<html" in page.lower()
                assert request("/api/features/preferences")[0] == 401
                token = (state / "browser-session-token").read_text().strip()
                status, preferences = request("/api/features/preferences", {"Cookie": "ui26_test_session=" + token})
                assert status == 200, (status, preferences)
                assert request("/api/health", {"Host": "invalid.example"})[0] == 403
                assert request("/api/health", {"Origin": "https://invalid.example"})[0] == 403
                print(json.dumps({"status": "PASS", "mode": "EXTERNAL_PROTOCOL_FIXTURES",
                    "features": len(health["features"]), "homepage": 200, "health": 200,
                    "anonymous_preferences": 401, "authenticated_preferences": 200,
                    "foreign_host": 403, "foreign_origin": 403, "production_verified": False}))
            except BaseException:
                log.flush()
                log.seek(0)
                print(log.read()[-5000:], file=sys.stderr)
                raise
            finally:
                # Only signal the process group created by this script.
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGINT)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGTERM)
                        process.wait(timeout=5)


if __name__ == "__main__":
    main()
