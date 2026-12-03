"""Spec 09 Backend & Real Local HTTP Server E2E Verification for Providers & Execution Environments.

Scope & External Dependency Boundary:
- Exercises REAL local `ThreadingHTTPServer` (`frontend/server/app.py`), REAL SQLite WAL (0o600),
  REAL 0o600 secret files, REAL local mock-LLM HTTP endpoint, and REAL `CloudOnboardingManager`
  with strict `ssh-keygen` / `known_hosts` pinning.
- Remote SSH commands use a deterministic mock-SSH `CommandRunner` and synthetic `~/.codex/auth.json`
  in temp dirs (live external cloud VPS / live paid OpenAI/Anthropic/Codex API keys are NOT_RUN).
"""
from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib import error as urllib_error
from urllib import request as urllib_request

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

ROOT = Path(__file__).resolve().parents[5]
FRONTEND_DIR = ROOT / "frontend"
for p in (str(ROOT), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from frontend.server.app import App, create_server  # noqa: E402
from frontend.server.features.providers_env.catalog import CodexAuthInspector  # noqa: E402


def _make_fake_jwt(payload: dict) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.fakesig"


def _write_known_hosts(path: Path, host: str, port: int = 22) -> str:
    target = host if port == 22 else f"[{host}]:{port}"
    blob = hashlib.sha256(f"{target}:ssh-ed25519".encode("utf-8")).digest()
    b64_blob = base64.b64encode(blob).decode("ascii")
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
    path.write_text(f"{target} ssh-ed25519 {b64_blob}\n", encoding="utf-8")
    return fp


def _http_json(url: str, method: str = "GET", body: dict | None = None, origin: str | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if origin:
        headers["Origin"] = origin
    req = urllib_request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib_request.urlopen(req, timeout=10) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib_error.HTTPError as exc:
        return int(exc.code), json.loads(exc.read().decode("utf-8"))


class _MockLLMState:
    def __init__(self) -> None:
        self.requests: list[dict] = []


def _start_mock_llm_server(state: _MockLLMState) -> tuple[ThreadingHTTPServer, int]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def do_GET(self):
            if self.path.endswith("/models") or self.path.endswith("/api/tags"):
                payload = {"models": [{"name": "qwen2.5:14b"}], "data": [{"id": "custom-model-1"}]}
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            body = json.loads(raw.decode("utf-8"))
            state.requests.append({
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "x_api_key": self.headers.get("x-api-key"),
                "body": body,
            })
            resp = {
                "id": "chatcmpl-local-1",
                "model": body.get("model"),
                "choices": [{"message": {"role": "assistant", "content": f"ok:{body.get('model')}"}}],
            }
            out = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, int(srv.server_address[1])


class ProvidersEnvE2ETests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="v18-prov-env-"))
        self.state_root = self.tmp / "state"
        self.state_root.mkdir(parents=True)
        os.chmod(self.state_root, 0o700)

        # Synthetic ~/.codex/auth.json (never leaked raw to API clients)
        self.codex_auth = self.tmp / "codex_auth.json"
        access_jwt = _make_fake_jwt({
            "exp": 4102444800,
            "email": "alice.tester@example.com",
            "https://api.openai.com/auth": {
                "chatgpt_plan_type": "plus",
                "chatgpt_account_id": "acct_9988776655",
            },
        })
        self.codex_auth.write_text(json.dumps({
            "auth_mode": "chatgpt",
            "tokens": {
                "access_token": access_jwt,
                "refresh_token": "rt_secret_do_not_leak_123456",
                "id_token": access_jwt,
                "account_id": "acct_9988776655",
            },
        }), encoding="utf-8")
        os.chmod(self.codex_auth, 0o600)

        # Known hosts & mock SSH runner
        self.known_hosts = self.tmp / "known_hosts"
        self.pinned_fp = _write_known_hosts(self.known_hosts, "cloud.test.local", 22)
        self.ssh_commands: list[list[str]] = []
        self.ssh_mode = "gui_vps"  # or "headless_cvm_unattested" / "spoofed_cvm"

        def mock_ssh_runner(argv, *, timeout=15.0):
            cmd_list = [str(a) for a in argv]
            if cmd_list[0] == "ssh-keygen":
                return subprocess.run(cmd_list, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
            self.ssh_commands.append(cmd_list)
            remote_cmd = cmd_list[-1]
            if "health_ok" in remote_cmd or "MIMI_READY" in remote_cmd:
                import re
                m_job = re.search(r"mimi-cloud/([A-Za-z0-9._-]+)", remote_cmd)
                job_id = m_job.group(1) if m_job else "job"
                if remote_cmd.rstrip().endswith('printf "stopped\\n"') or "\nstop\n" in remote_cmd:
                    return subprocess.CompletedProcess(cmd_list, 0, "stopped\n", "")
                return subprocess.CompletedProcess(
                    cmd_list,
                    0,
                    f"health_ok pid=4242 provider=byo_ssh root=/home/ubuntu/.mimi-cloud/{job_id}\nMIMI_READY\n",
                    "",
                )
            if "uname -s" in remote_cmd:
                if self.ssh_mode == "gui_vps":
                    out = "Linux\nx86_64\nNAME FSTYPE\nvda1 crypto_LUKS\nGUI_SUPPORTED\n"
                elif self.ssh_mode == "headless_cvm_unattested":
                    out = "Linux\nx86_64\nNAME FSTYPE\nvda1 ext4\nGUI_UNSUPPORTED\n"
                else:
                    out = "Linux\nx86_64\nNAME FSTYPE\nvda1 crypto_LUKS\n/dev/sev-guest\ncvm_attested=1\nGUI_UNSUPPORTED\n"
                return subprocess.CompletedProcess(cmd_list, 0, out, "")
            return subprocess.CompletedProcess(cmd_list, 0, "", "")

        def mock_mac_probe_runner(argv, *, timeout=8.0):
            cmd = " ".join(str(x) for x in argv)
            if "fdesetup" in cmd:
                return subprocess.CompletedProcess(argv, 0, "FileVault is On.\n", "")
            if "csrutil" in cmd:
                return subprocess.CompletedProcess(argv, 0, "System Integrity Protection status: enabled.\n", "")
            if "diskutil" in cmd:
                return subprocess.CompletedProcess(argv, 0, "Sealed: Yes\nFileVault: Yes\n", "")
            if "sysctl" in cmd:
                return subprocess.CompletedProcess(argv, 0, "1\n", "")
            if "system_profiler" in cmd:
                return subprocess.CompletedProcess(argv, 0, "Model Name: MacBook Pro\nModel Identifier: Mac15,3\nChip: Apple M3\nMemory: 16 GB\n", "")
            if "codesign" in cmd:
                return subprocess.CompletedProcess(argv, 0, "Identifier=com.mimi.desktop\nFlags=0x10000(runtime)\n", "")
            return subprocess.CompletedProcess(argv, 0, "", "")

        self.llm_state = _MockLLMState()
        self.llm_srv, self.llm_port = _start_mock_llm_server(self.llm_state)

        self.app = App(
            root=FRONTEND_DIR,
            fixture=False,
            services={
                "v18_state_root": self.state_root,
                "codex_auth_path": self.codex_auth,
                "cloud_ssh_runner": mock_ssh_runner,
                "mac_probe_runner": mock_mac_probe_runner,
            },
        )
        # Local host session only (NO Mimi official account sign-in!)
        self.app.set_auth_provider(lambda _req: {
            "authenticated": True,
            "principal": "local-host-owner",
            "profile": "default",
        })
        self.app.register_features()
        self.http_srv = create_server(self.app, port=0)
        self.port = int(self.http_srv.server_address[1])
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.http_srv.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.http_srv.shutdown()
        self.http_srv.server_close()
        self.llm_srv.shutdown()
        self.llm_srv.server_close()
        for store_key in ("providers_store", "environments_store"):
            st = self.app.services.get(store_key)
            if st is not None:
                st.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_to_09_full_e2e_lifecycle(self) -> None:
        # 1. 3-Identity Decoupling: no Mimi official account signed in, yet Settings IA & Providers work!
        st, ia = _http_json(f"{self.base}/api/features/settings_ia")
        self.assertEqual(st, 200)
        self.assertEqual(ia["variant"], "A")
        self.assertEqual(len(ia["sections"]), 8)
        self.assertFalse(ia["identities"]["mimi_account"]["signed_in"])
        self.assertTrue(ia["identities"]["decoupled"])

        # 2. BYOK save + 0600 key vault + secret non-echo + actual HTTP routing
        secret_key = "sk-byok-test-secret-9876543210"
        st, conn_res = _http_json(
            f"{self.base}/api/features/providers/connect",
            "POST",
            {
                "provider_id": "openai",
                "protocol": "openai_chat",
                "base_url": f"http://127.0.0.1:{self.llm_port}/v1",
                "model_id": "gpt-5-mini",
                "api_key": secret_key,
            },
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertTrue(conn_res["provider"]["ready"])
        self.assertEqual(conn_res["provider"]["readiness_stage"], "configured")
        self.assertFalse(conn_res["provider"]["inference_verified"])
        self.assertNotIn(secret_key, json.dumps(conn_res))
        self.assertTrue(conn_res["provider"]["credential_hint"].endswith("3210"))
        key_files = list((self.state_root / "secrets").glob("provider-*.key"))
        self.assertEqual(len(key_files), 1)
        self.assertEqual(stat.S_IMODE(key_files[0].stat().st_mode), 0o600)

        # 3. Custom API endpoint + probe + model role switch + actual HTTP dispatch
        st, custom_res = _http_json(
            f"{self.base}/api/features/providers/connect",
            "POST",
            {
                "provider_id": "custom:vllm",
                "display_name": "Local vLLM",
                "protocol": "openai_chat",
                "base_url": f"http://127.0.0.1:{self.llm_port}/v1",
                "model_id": "custom-model-1",
                "api_key": "sk-custom-secret-55555555",
            },
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(custom_res["provider"]["group"], "custom_local")
        self.assertEqual(custom_res["provider"]["readiness_stage"], "configured")

        st, probe_res = _http_json(f"{self.base}/api/features/providers/custom:vllm/probe", "POST", {}, origin=self.base)
        self.assertEqual(st, 200)
        self.assertTrue(probe_res["ok"])
        self.assertEqual(probe_res["probe"]["status"], "models_discovered")
        self.assertEqual(probe_res["probe"]["discovery_status"], "discovered")
        self.assertFalse(probe_res["probe"]["inference_verified"])
        self.assertIn("custom-model-1", probe_res["probe"]["discovered_models"])
        custom_after_probe = [p for p in probe_res["catalog"]["connected_providers"] if p["provider_id"] == "custom:vllm"][0]
        self.assertEqual(custom_after_probe["readiness_stage"], "models_discovered")
        self.assertFalse(custom_after_probe["inference_verified"])

        # Reject credentials embedded in URL
        st, bad_url = _http_json(
            f"{self.base}/api/features/providers/connect",
            "POST",
            {"provider_id": "custom:bad", "base_url": "https://user:pass@evil.example/v1", "model_id": "m1"},
            origin=self.base,
        )
        self.assertEqual(st, 400)
        self.assertEqual(bad_url["error"]["code"], "INVALID_ENDPOINT_URL")

        # 4. Codex state reuse without leaking raw tokens
        st, codex_res = _http_json(
            f"{self.base}/api/features/providers/codex/reuse",
            "POST",
            {"model_id": "gpt-5.3-codex"},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        dumped_codex = json.dumps(codex_res)
        self.assertNotIn("rt_secret_do_not_leak_123456", dumped_codex)
        self.assertNotIn("fakesig", dumped_codex)
        self.assertEqual(codex_res["catalog"]["codex_auth"]["plan_type"], "plus")
        self.assertEqual(codex_res["catalog"]["codex_auth"]["email_masked"], "al***@example.com")

        st, roles_after_codex = _http_json(f"{self.base}/api/features/model_roles")
        self.assertEqual(st, 200)
        self.assertEqual(roles_after_codex["version"], 1)
        self.assertEqual(roles_after_codex["roles"]["coordinator"]["provider_id"], "openai-codex")
        self.assertEqual(roles_after_codex["roles"]["coordinator"]["model_id"], "gpt-5.3-codex")

        # 5. Model Role switching + real inference routing
        st, roles_res = _http_json(
            f"{self.base}/api/features/model_roles",
            "PATCH",
            {
                "expected_version": roles_after_codex["version"],
                "roles": {
                    "coordinator": {"provider_id": "openai", "model_id": "gpt-5-mini"},
                    "auxiliary": {"provider_id": "custom:vllm", "model_id": "custom-model-1"},
                    "worker": {"provider_id": "openai-codex", "model_id": "gpt-5.3-codex"},
                },
            },
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(roles_res["version"], 2)

        # Stale version triggers 409 VERSION_CONFLICT
        st_conflict, _ = _http_json(
            f"{self.base}/api/features/model_roles",
            "PATCH",
            {"expected_version": 1, "roles": {"coordinator": {"provider_id": "openai", "model_id": "gpt-5"}}},
            origin=self.base,
        )
        self.assertEqual(st_conflict, 409)

        # Dispatch real HTTP completion through coordinator (BYOK OpenAI -> local mock LLM)
        st, test_coord = _http_json(
            f"{self.base}/api/features/model_roles/test-route",
            "POST",
            {"role_id": "coordinator", "prompt": "hello coordinator"},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(test_coord["response"]["choices"][0]["message"]["content"], "ok:gpt-5-mini")
        self.assertEqual(self.llm_state.requests[-1]["auth"], f"Bearer {secret_key}")

        # Switch auxiliary -> custom:vllm and dispatch
        st, test_aux = _http_json(
            f"{self.base}/api/features/model_roles/test-route",
            "POST",
            {"role_id": "auxiliary", "prompt": "hello aux"},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(test_aux["readiness_stage"], "inference_verified")
        self.assertEqual(test_aux["response"]["choices"][0]["message"]["content"], "ok:custom-model-1")
        st, cat_after_inf = _http_json(f"{self.base}/api/features/providers")
        self.assertEqual(st, 200)
        verified_custom = [p for p in cat_after_inf["connected_providers"] if p["provider_id"] == "custom:vllm"][0]
        self.assertEqual(verified_custom["readiness_stage"], "inference_verified")
        self.assertTrue(verified_custom["inference_verified"])

        # 6. Cloud PC SSH import (rejects raw private key; enforces known_hosts pinning)
        st_raw_key, err_raw = _http_json(
            f"{self.base}/api/features/environments/cloud/import",
            "POST",
            {
                "host": "cloud.test.local",
                "username": "ubuntu",
                "known_hosts_path": str(self.known_hosts),
                "ssh_identity_path": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc",
            },
            origin=self.base,
        )
        self.assertEqual(st_raw_key, 400)
        self.assertEqual(err_raw["error"]["code"], "RAW_PRIVATE_KEY_FORBIDDEN")

        # Unpinned host fails closed on probe
        st, bad_host = _http_json(
            f"{self.base}/api/features/environments/cloud/import",
            "POST",
            {"env_id": "cloud-unpinned", "host": "unknown.test.local", "username": "ubuntu", "known_hosts_path": str(self.known_hosts)},
            origin=self.base,
        )
        self.assertEqual(st, 201)
        st_unpin, unpin_err = _http_json(f"{self.base}/api/features/environments/cloud/cloud-unpinned/probe", "POST", {}, origin=self.base)
        self.assertEqual(st_unpin, 403)
        self.assertEqual(unpin_err["error"]["code"], "E_SSH_HOST_KEY_UNPINNED")

        # Valid Cloud PC import -> probe -> install -> start -> pair
        st, imp = _http_json(
            f"{self.base}/api/features/environments/cloud/import",
            "POST",
            {"env_id": "cloud-main", "host": "cloud.test.local", "username": "ubuntu", "known_hosts_path": str(self.known_hosts)},
            origin=self.base,
        )
        self.assertEqual(st, 201)
        st, probed = _http_json(f"{self.base}/api/features/environments/cloud/cloud-main/probe", "POST", {}, origin=self.base)
        self.assertEqual(st, 200)
        self.assertEqual(probed["environment"]["security_tier"]["tier_id"], "standard_vps")
        self.assertTrue(probed["environment"]["capabilities"]["gui"])

        st, installed = _http_json(f"{self.base}/api/features/environments/cloud/cloud-main/install", "POST", {}, origin=self.base)
        self.assertEqual(st, 200)
        self.assertEqual(installed["environment"]["status"], "ready")

        st, started = _http_json(f"{self.base}/api/features/environments/cloud/cloud-main/start", "POST", {}, origin=self.base)
        self.assertEqual(st, 200)
        self.assertEqual(started["environment"]["status"], "running")

        pair_url = f"{self.base}/api/features/environments/cloud/cloud-main/pair"
        key = ed25519.Ed25519PrivateKey.generate()
        pair_body = {
            "device_algorithm": "ed25519",
            "principal": "untrusted-request-principal",
            "device_public_key_pem": key.public_key().public_bytes(
                serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
            ).decode("ascii"),
        }
        st, waiting = _http_json(pair_url, "POST", pair_body, origin=self.base)
        self.assertEqual(st, 409)
        self.assertEqual(waiting["error"]["code"], "WAIT_DEVICE_SIGNATURE")
        details = waiting["error"]["details"]
        signature = key.sign(base64.b64decode(details["signing_payload_b64"]))
        pair_body.update(challenge_id=details["challenge"]["challenge_id"],
                         signature=base64.urlsafe_b64encode(signature).decode("ascii"))
        st, paired = _http_json(pair_url, "POST", pair_body, origin=self.base)
        self.assertEqual(st, 200)
        self.assertTrue(paired["environment"]["paired"])
        device = self.app.services["environments_store"].cloud._attestation.get_device(paired["environment"]["paired_device_id"])
        self.assertEqual(device.principal, "local-host-owner")

        # 7. Remote desktop frame + input readback
        st, frame_res = _http_json(
            f"{self.base}/api/features/environments/cloud-main/desktop/frame",
            "POST",
            {"width": 1280, "height": 800, "mime_type": "image/png", "frame_b64": "ZmFrZXBuZ2ZyYW1l"},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(frame_res["frame"]["frame_seq"], 1)

        st, inp_res = _http_json(
            f"{self.base}/api/features/environments/cloud-main/desktop/input",
            "POST",
            {"type": "click", "x": 320, "y": 240, "client_seq": 42},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertTrue(inp_res["receipt"]["acked"])
        self.assertEqual(inp_res["receipt"]["echo"]["x"], 320.0)
        self.assertEqual(inp_res["receipt"]["frame_seq_at_input"], 1)

        # Out-of-bounds desktop input rejected
        st_oob, _ = _http_json(
            f"{self.base}/api/features/environments/cloud-main/desktop/input",
            "POST",
            {"type": "click", "x": 9999, "y": 100},
            origin=self.base,
        )
        self.assertEqual(st_oob, 400)

        # 8. Background run continuity across client disconnect/reconnect
        st, run_start = _http_json(
            f"{self.base}/api/features/environments/cloud-main/runs",
            "POST",
            {"title": "Long Build", "client_session_id": "mac-client-1"},
            origin=self.base,
        )
        self.assertEqual(st, 201)
        run_id = run_start["run_id"]
        _http_json(f"{self.base}/api/features/environments/cloud-main/runs/{run_id}/disconnect", "POST", {}, origin=self.base)
        st, disc_ev = _http_json(
            f"{self.base}/api/features/environments/cloud-main/runs/{run_id}/event",
            "POST",
            {"kind": "progress", "message": "step 2 completed while offline"},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(disc_ev["status"], "running")
        self.assertFalse(disc_ev["client_connected"])

        st, reconnected = _http_json(
            f"{self.base}/api/features/environments/cloud-main/runs/{run_id}/reconnect",
            "POST",
            {"client_session_id": "ios-client-2", "since_seq": 1},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertTrue(reconnected["client_connected"])
        self.assertEqual(reconnected["client_session_id"], "ios-client-2")
        self.assertTrue(any(e["message"] == "step 2 completed while offline" for e in reconnected["events"]))

        # 9. Security tier honesty:
        # 9a) Unattested Linux claiming CVM -> downgraded to unverified (never hardware_cvm_snp_tdx!)
        self.ssh_mode = "headless_cvm_unattested"
        _http_json(
            f"{self.base}/api/features/environments/cloud/import",
            "POST",
            {
                "env_id": "cloud-unattested-cvm",
                "host": "cloud.test.local",
                "username": "ubuntu",
                "known_hosts_path": str(self.known_hosts),
                "cvm_platform": "amd_sev_snp",
                "hardware_cvm_attestation_verified": True,  # spoofed client flag!
            },
            origin=self.base,
        )
        st, unatt = _http_json(
            f"{self.base}/api/features/environments/cloud/cloud-unattested-cvm/probe",
            "POST",
            {"attestation_report_verified": False},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(unatt["environment"]["security_tier"]["tier_id"], "unverified")
        self.assertFalse(unatt["environment"]["capabilities"]["gui"])
        # Headless desktop fails closed
        st_headless, _ = _http_json(
            f"{self.base}/api/features/environments/cloud-unattested-cvm/desktop/input",
            "POST",
            {"type": "click", "x": 10, "y": 10},
            origin=self.base,
        )
        self.assertEqual(st_headless, 409)

        # 9b) An SSH marker and a caller claim cannot attest Linux SEV-SNP.
        self.ssh_mode = "spoofed_cvm"
        st, att = _http_json(
            f"{self.base}/api/features/environments/cloud/cloud-unattested-cvm/probe",
            "POST",
            {"attestation_report_verified": True},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(att["environment"]["security_tier"]["tier_id"], "standard_vps")
        self.assertFalse(att["environment"]["security_tier"]["is_hardware_cvm"])

        # 10. Cross-client API parity (Mac writes -> iOS reads same state & updates -> Web sees convergence)
        st, sync_mac = _http_json(
            f"{self.base}/api/features/settings_ia/sync",
            "POST",
            {
                "expected_version": 1,
                "client_surface": "macos_native",
                "active_environment_id": "cloud-main",
                "appearance": {"theme_mode": "dark", "color_theme": "quiet-violet", "presentation_mode": "normal", "font_id": "sys"},
            },
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(sync_mac["sync"]["version"], 2)
        self.assertEqual(sync_mac["sync"]["active_environment_id"], "cloud-main")

        st, sync_ios_read = _http_json(f"{self.base}/api/features/settings_ia/sync")
        self.assertEqual(st, 200)
        self.assertEqual(sync_ios_read["sync"]["appearance"]["color_theme"], "quiet-violet")
        self.assertEqual(sync_ios_read["sync"]["appearance"]["theme_mode"], "dark")
        self.assertEqual(sync_ios_read["active_environment"]["env_id"], "cloud-main")

        # Stale sync rejected with 409
        st_stale, _ = _http_json(
            f"{self.base}/api/features/settings_ia/sync",
            "POST",
            {"expected_version": 1, "client_surface": "ios_native"},
            origin=self.base,
        )
        self.assertEqual(st_stale, 409)

    def test_local_apple_silicon_sep_honesty_and_cold_restart_persistence(self) -> None:
        # Local Mac probe returns apple_silicon_sep (MAC_LOCAL_CONFIDENTIAL), never hardware_cvm_snp_tdx
        st, local_res = _http_json(f"{self.base}/api/features/environments/local/probe", "POST", {}, origin=self.base)
        self.assertEqual(st, 200)
        tier = local_res["environment"]["security_tier"]
        self.assertIn(tier["tier_id"], ("apple_silicon_sep", "standard_vps", "unverified"))
        self.assertNotEqual(tier["tier_id"], "hardware_cvm_snp_tdx")
        self.assertFalse(tier["is_hardware_cvm"])

        # Connect BYOK provider and switch coordinator role, then simulate cold restart
        _http_json(
            f"{self.base}/api/features/providers/connect",
            "POST",
            {
                "provider_id": "deepseek",
                "protocol": "openai_chat",
                "base_url": f"http://127.0.0.1:{self.llm_port}/v1",
                "model_id": "deepseek-chat",
                "api_key": "sk-ds-persist-12345678",
            },
            origin=self.base,
        )
        _http_json(
            f"{self.base}/api/features/model_roles",
            "PATCH",
            {"expected_version": 0, "roles": {"coordinator": {"provider_id": "deepseek", "model_id": "deepseek-chat"}}},
            origin=self.base,
        )
        # Re-open fresh App on same state_root
        self.http_srv.shutdown()
        self.http_srv.server_close()
        for store_key in ("providers_store", "environments_store"):
            st_obj = self.app.services.get(store_key)
            if st_obj is not None:
                st_obj.close()

        app2 = App(
            root=FRONTEND_DIR,
            fixture=False,
            services={"v18_state_root": self.state_root, "codex_auth_path": self.codex_auth},
        )
        app2.set_auth_provider(lambda _req: {"authenticated": True, "principal": "local-host-owner", "profile": "default"})
        app2.register_features()
        srv2 = create_server(app2, port=0)
        port2 = int(srv2.server_address[1])
        threading.Thread(target=srv2.serve_forever, daemon=True).start()
        self.app = app2
        self.http_srv = srv2
        base2 = f"http://127.0.0.1:{port2}"

        st2, route2 = _http_json(f"{base2}/api/features/model_roles/resolve", "POST", {"role_id": "coordinator"}, origin=base2)
        self.assertEqual(st2, 200)
        self.assertEqual(route2["provider_id"], "deepseek")
        self.assertEqual(route2["model_id"], "deepseek-chat")
        self.assertTrue(route2["credential_configured"])

        # Verify decoupled identity-scope endpoint
        st_id, id_scope = _http_json(f"{base2}/api/features/auth/identity-scope")
        self.assertEqual(st_id, 200)
        self.assertTrue(id_scope["decoupled"])
        self.assertFalse(id_scope["mimi_account_required_for_byok"])
        self.assertFalse(id_scope["mimi_account_required_for_cloud_pc"])

    def test_codex_reuse_gpt62_sol_high_reasoning_and_runtime_seeding(self) -> None:
        from deploy.mimi_cli.mimi_product_runtime import seed_codex_oauth_default_role
        from server.features.providers_env.providers_store import ProvidersStore, ProvidersStoreError

        # 1. Catalog exposes gpt-6.2-sol as default while keeping legacy models intact
        st, cat_res = _http_json(f"{self.base}/api/features/providers")
        self.assertEqual(st, 200)
        codex_entry = [p for p in cat_res["catalog_by_group"]["subscriptions"] if p["provider_id"] == "openai-codex"][0]
        self.assertEqual(codex_entry["default_model"], "gpt-6.2-sol")
        for expected_model in ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6-sol", "gpt-5.3-codex"):
            self.assertIn(expected_model, codex_entry["models"])

        # 2. HTTP /api/features/providers/codex/reuse defaults to gpt-6.2-sol + reasoning_effort="high" on coordinator
        st, reuse_res = _http_json(
            f"{self.base}/api/features/providers/codex/reuse",
            "POST",
            {},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(reuse_res["provider"]["provider_id"], "openai-codex")
        self.assertEqual(reuse_res["provider"]["default_model"], "gpt-6.2-sol")
        self.assertEqual(reuse_res["provider"]["auth_source"], "codex_auth_reuse")
        dumped = json.dumps(reuse_res)
        self.assertNotIn("rt_secret_do_not_leak_123456", dumped)
        self.assertNotIn("fakesig", dumped)

        st, roles_res = _http_json(f"{self.base}/api/features/model_roles")
        self.assertEqual(st, 200)
        coord = roles_res["roles"]["coordinator"]
        self.assertEqual(coord["provider_id"], "openai-codex")
        self.assertEqual(coord["model_id"], "gpt-6.2-sol")
        self.assertEqual(coord["reasoning_effort"], "high")

        st, resolved = _http_json(
            f"{self.base}/api/features/model_roles/resolve",
            "POST",
            {"role_id": "coordinator", "allow_fallback": False},
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(resolved["provider_id"], "openai-codex")
        self.assertEqual(resolved["model_id"], "gpt-6.2-sol")
        self.assertEqual(resolved["reasoning_effort"], "high")
        self.assertEqual(resolved["protocol"], "codex_responses")
        self.assertEqual(resolved["base_url"], "https://chatgpt.com/backend-api/codex/responses")

        # 3. Validate reasoning_effort ("low"|"medium"|"high"|"xhigh") via store & PATCH /model_roles
        st, patch_xhigh = _http_json(
            f"{self.base}/api/features/model_roles",
            "PATCH",
            {
                "expected_version": roles_res["version"],
                "roles": {
                    "coordinator": {
                        "provider_id": "openai-codex",
                        "model_id": "gpt-6.2-sol",
                        "reasoning_effort": "xhigh",
                    }
                },
            },
            origin=self.base,
        )
        self.assertEqual(st, 200)
        self.assertEqual(patch_xhigh["roles"]["coordinator"]["reasoning_effort"], "xhigh")

        st_bad, bad_effort = _http_json(
            f"{self.base}/api/features/model_roles",
            "PATCH",
            {
                "expected_version": patch_xhigh["version"],
                "roles": {
                    "coordinator": {
                        "provider_id": "openai-codex",
                        "model_id": "gpt-6.2-sol",
                        "reasoning_effort": "ultra",
                    }
                },
            },
            origin=self.base,
        )
        self.assertEqual(st_bad, 400)
        self.assertEqual(bad_effort["error"]["code"], "INVALID_INPUT")

        p_store: ProvidersStore = self.app.services["providers_store"]
        for valid_effort in ("low", "medium", "high", "xhigh"):
            p_store.reuse_codex_auth(model_id="gpt-6.2-sol", reasoning_effort=valid_effort)
            self.assertEqual(p_store.get_model_roles()["roles"]["coordinator"]["reasoning_effort"], valid_effort)
        with self.assertRaises(ProvidersStoreError) as exc_ctx:
            p_store.reuse_codex_auth(model_id="gpt-6.2-sol", reasoning_effort="invalid")
        self.assertEqual(exc_ctx.exception.status, 400)

        # Ensure raw tokens were never persisted into SQLite DB
        db_bytes = (self.state_root / "providers_env.sqlite3").read_bytes()
        self.assertNotIn(b"rt_secret_do_not_leak_123456", db_bytes)
        self.assertNotIn(b"fakesig", db_bytes)

        # 4. ProductRuntime Codex OAuth default role seeding on fresh state_root (idempotent, non-overwriting)
        fresh_state = self.tmp / "fresh_runtime_v18_state"
        fresh_state.mkdir(mode=0o700)
        seeded = seed_codex_oauth_default_role(fresh_state, codex_auth_path=self.codex_auth)
        self.assertIsNotNone(seeded)
        self.assertEqual(seeded["provider_id"], "openai-codex")
        self.assertEqual(seeded["default_model"], "gpt-6.2-sol")

        seeded_store = ProvidersStore(fresh_state, codex_inspector=CodexAuthInspector(auth_path=self.codex_auth))
        try:
            route = seeded_store.resolve_route("coordinator", allow_fallback=False)
            self.assertEqual(route["provider_id"], "openai-codex")
            self.assertEqual(route["model_id"], "gpt-6.2-sol")
            self.assertEqual(route["reasoning_effort"], "high")
            seeded_store.update_model_roles(
                {"coordinator": {"provider_id": "openai", "model_id": "gpt-5", "reasoning_effort": "low"}},
                expected_version=seeded_store.get_model_roles()["version"],
            )
        finally:
            seeded_store.close()

        # Subsequent seeding must NOT overwrite user-configured coordinator role
        self.assertIsNone(seed_codex_oauth_default_role(fresh_state, codex_auth_path=self.codex_auth))
        verify_store = ProvidersStore(fresh_state, codex_inspector=CodexAuthInspector(auth_path=self.codex_auth))
        try:
            coord_after = verify_store.get_model_roles()["roles"]["coordinator"]
            self.assertEqual(coord_after["provider_id"], "openai")
            self.assertEqual(coord_after["model_id"], "gpt-5")
            self.assertEqual(coord_after["reasoning_effort"], "low")
        finally:
            verify_store.close()

    def test_codex_responses_dispatch_sse_and_zero_leak(self) -> None:
        from frontend.server.features.providers_env.providers_store import (
            ProvidersStore,
            _default_http_post,
        )

        # 1. Verify _default_http_post parses text/event-stream SSE responses cleanly
        sse_captured: dict = {}

        class SSEHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                sse_captured["auth"] = self.headers.get("Authorization")
                sse_captured["account"] = self.headers.get("chatgpt-account-id")
                sse_captured["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                chunks = (
                    'event: response.output_text.delta\n'
                    'data: {"type":"response.output_text.delta","delta":"CODEX_SOL62_"}\n\n'
                    'event: response.output_text.delta\n'
                    'data: {"type":"response.output_text.delta","delta":"HIGH_OK"}\n\n'
                    'event: response.completed\n'
                    'data: {"type":"response.completed","response":{"id":"resp_1","model":"gpt-6.2-sol","status":"completed"}}\n\n'
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Content-Length", str(len(chunks)))
                self.end_headers()
                self.wfile.write(chunks)

        sse_srv = ThreadingHTTPServer(("127.0.0.1", 0), SSEHandler)
        threading.Thread(target=sse_srv.serve_forever, daemon=True).start()
        try:
            # Verify ProvidersStore.dispatch_test_completion routes to https://chatgpt.com/backend-api/codex/responses
            seen_requests: list[dict] = []

            def proxy_post(url: str, headers: dict[str, str], body: dict, timeout: float):
                seen_requests.append({
                    "url": url,
                    "headers": dict(headers),
                    "body": dict(body),
                    "timeout": timeout,
                })
                return _default_http_post(
                    f"http://127.0.0.1:{sse_srv.server_address[1]}/responses",
                    headers,
                    body,
                    timeout,
                )

            codex_state = self.tmp / "codex_dispatch_state"
            store = ProvidersStore(
                codex_state,
                codex_inspector=CodexAuthInspector(auth_path=self.codex_auth),
                http_post=proxy_post,
            )
            try:
                store.reuse_codex_auth(model_id="gpt-6.2-sol", reasoning_effort="high")
                res = store.dispatch_test_completion("coordinator", "ping", allow_fallback=False)
                self.assertTrue(res["ok"])
                self.assertEqual(res["http_status"], 200)
                self.assertEqual(res["endpoint"], "https://chatgpt.com/backend-api/codex/responses")
                self.assertEqual(res["response"]["output_text"], "CODEX_SOL62_HIGH_OK")
                self.assertTrue(bool(res["inference_verified_at"]))

                self.assertEqual(len(seen_requests), 1)
                req = seen_requests[0]
                self.assertEqual(req["url"], "https://chatgpt.com/backend-api/codex/responses")
                self.assertEqual(req["timeout"], 45.0)
                self.assertEqual(req["headers"]["chatgpt-account-id"], "acct_9988776655")
                self.assertTrue(req["headers"]["Authorization"].startswith("Bearer "))
                self.assertEqual(req["headers"]["Accept"], "text/event-stream")
                self.assertEqual(req["body"]["model"], "gpt-6.2-sol")
                self.assertEqual(req["body"]["reasoning"], {"effort": "high"})
                self.assertIs(req["body"]["store"], False)
                self.assertIs(req["body"]["stream"], True)
                self.assertEqual(req["body"]["input"], [{"role": "user", "content": "ping"}])

                # Zero token leakage in response or SQLite
                res_json = json.dumps(res, ensure_ascii=False)
                self.assertNotIn("fakesig", res_json)
                self.assertNotIn("rt_secret_do_not_leak_123456", res_json)
                db_bytes = (codex_state / "providers_env.sqlite3").read_bytes()
                self.assertNotIn(b"fakesig", db_bytes)
                self.assertNotIn(b"rt_secret_do_not_leak_123456", db_bytes)
                self.assertEqual(list((codex_state / "secrets").iterdir()), [])
            finally:
                store.close()
        finally:
            sse_srv.shutdown()
            sse_srv.server_close()


if __name__ == "__main__":
    unittest.main()
