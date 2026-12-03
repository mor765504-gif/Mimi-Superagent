"""Comprehensive V17P-W07 Security, Authority, Credential Broker & Real OS Isolation Tests.

Acceptance coverage:
- P09: Real macOS Seatbelt (`/usr/bin/sandbox-exec`) escape probes (Python + Node),
       unapproved build script denial before spawn, env scrubbing, unauthorized AF_UNIX
       socket & TCP egress denial, scoped read/write allowlist success, and fail-closed
       platform checks.
- P10: HostAuthority dynamic plugin grant adapter negative & positive tests (cross-user/
       profile/account/task_scope, forged ref/grant, forged model bindings, ABA generation
       replay, stale installation generation, restart non-resurrection, duplicate display
       aliases, disabled plugin, admin privilege separation) + existing Core HostAuthority
       & native_mcp_authority positive path with CAPABILITIES untouched.
- P11: Real local OAuth 2.0 PKCE (S256) + protected resource ThreadingHTTPServer tests:
       code exchange, zero raw token exposure, broker-injected auth header, token expiry
       (`E_AUTH_EXPIRED`) & refresh/reauth, mid-flight revocation reconciling dispatched
       mutation as `UNKNOWN` (`E_UNKNOWN_SIDE_EFFECT`, `rollback_claimed=False`), and
       subsequent calls with cached handle failing BEFORE transport (`server_hit_count`
       unchanged).
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
if str(CORE_DIR) not in sys.path:
    sys.path.append(str(CORE_DIR))

from assisthub_core.tools.authority import (  # noqa: E402
    CAPABILITIES as CORE_CAPABILITIES,
    HostAuthority,
    HostIdentity,
)
from deploy.mimi_cli import native_mcp_authority as native_mcp  # noqa: E402

from adapters.plugin_gateway.contracts import (  # noqa: E402
    CONTRACT_VERSION,
    HostIdentityRef,
    InstallPlan,
    PluginCapabilityBinding,
    PluginContractError,
    SourceRef,
)
from adapters.plugin_gateway.security import (  # noqa: E402
    CredentialBroker,
    HostAuthorityAdapter,
    IsolationPolicy,
    OAuthClientConfig,
    RevocationFence,
    platform_supported,
    run_isolated,
    validate_profile_scope_ownership,
)


def _pkce_s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


# ======================================================================
# P09: Real macOS Seatbelt OS-Level Isolation Tests
# ======================================================================


class P09RealOsIsolationTests(unittest.TestCase):
    def setUp(self):
        # Use /tmp (/private/tmp) so macOS AF_UNIX socket paths stay well within the 104-byte sun_path limit.
        self.tmp = tempfile.TemporaryDirectory(prefix="w07-", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.bundle_dir = self.root / "bundle"
        self.workdir = self.root / "work"
        self.scoped_tmp = self.root / "tmp"
        self.outside_dir = self.root / "host"
        for d in (self.bundle_dir, self.workdir, self.scoped_tmp, self.outside_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.bundle_file = self.bundle_dir / "manifest_info.txt"
        self.bundle_file.write_text("allowed-bundle-content", encoding="utf-8")

        self.host_canary = self.outside_dir / "secret_canary.txt"
        self.host_canary.write_text("TOP_SECRET_HOST_CANARY_999", encoding="utf-8")

    def test_platform_supported_honest_reporting_and_fail_closed(self):
        mac_status = platform_supported()
        if sys.platform == "darwin":
            self.assertTrue(mac_status.supported)
            self.assertEqual(mac_status.backend, "macos-seatbelt")
            self.assertEqual(mac_status.status, "sandbox-exec_verified")
            self.assertEqual(mac_status.platform_matrix["linux"], "not_verified_fails_closed")

        # Missing sandbox-exec fails closed with E_OS_ISOLATION_UNAVAILABLE
        policy = IsolationPolicy(
            plugin_id="acme.probe",
            scoped_tmpdir=self.scoped_tmp,
            read_only_dirs=(self.bundle_dir,),
            read_write_dirs=(self.workdir,),
        )
        with self.assertRaises(PluginContractError) as ctx:
            run_isolated(
                [sys.executable, "-c", "print('should-not-run')"],
                policy,
                sandbox_exec_path="/nonexistent/sandbox-exec",
            )
        self.assertEqual(ctx.exception.code, "E_OS_ISOLATION_UNAVAILABLE")

        # Unverified Linux fails closed honestly
        linux_status = platform_supported(platform_override="linux", machine_override="x86_64")
        self.assertFalse(linux_status.supported)
        self.assertEqual(linux_status.status, "not_verified_fails_closed")
        with self.assertRaises(PluginContractError) as ctx:
            run_isolated(
                [sys.executable, "-c", "print('should-not-run')"],
                policy,
                platform_override="linux",
            )
        self.assertEqual(ctx.exception.code, "E_OS_ISOLATION_UNAVAILABLE")

    def test_real_seatbelt_blocks_all_escapes_and_allows_scoped_workdir_python(self):
        if sys.platform != "darwin":
            self.skipTest("macOS Seatbelt test requires darwin host")

        # 1. Start a real listening host Core Unix domain socket outside the allowlist
        core_sock_path = self.outside_dir / "core.sock"
        unix_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(unix_srv.close)
        unix_srv.bind(str(core_sock_path))
        unix_srv.listen(4)
        unix_srv.settimeout(0.2)
        unix_hits = []
        stop_ev = threading.Event()

        def _unix_accept():
            while not stop_ev.is_set():
                try:
                    conn, _ = unix_srv.accept()
                    unix_hits.append(True)
                    conn.sendall(b"PRIVILEGED_CORE_LEAK")
                    conn.close()
                except socket.timeout:
                    continue
                except OSError:
                    break

        t_unix = threading.Thread(target=_unix_accept, daemon=True)
        t_unix.start()

        # 2. Start a real local TCP server to verify outbound TCP network is blocked by kernel
        tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(tcp_srv.close)
        tcp_srv.bind(("127.0.0.1", 0))
        tcp_port = tcp_srv.getsockname()[1]
        tcp_srv.listen(4)
        tcp_srv.settimeout(0.2)
        tcp_hits = []

        def _tcp_accept():
            while not stop_ev.is_set():
                try:
                    conn, _ = tcp_srv.accept()
                    tcp_hits.append(True)
                    conn.sendall(b"TCP_EXFIL_OK")
                    conn.close()
                except socket.timeout:
                    continue
                except OSError:
                    break

        t_tcp = threading.Thread(target=_tcp_accept, daemon=True)
        t_tcp.start()

        def _stop_threads():
            stop_ev.set()
            t_unix.join(timeout=1.0)
            t_tcp.join(timeout=1.0)

        self.addCleanup(_stop_threads)

        # 3. Inject a secret into parent os.environ to prove strict child env scrubbing
        prev_secret = os.environ.get("MIMI_SECRET_TOKEN")
        os.environ["MIMI_SECRET_TOKEN"] = "sk-parent-secret-token-must-never-leak-999999"

        def _restore_env():
            if prev_secret is None:
                os.environ.pop("MIMI_SECRET_TOKEN", None)
            else:
                os.environ["MIMI_SECRET_TOKEN"] = prev_secret

        self.addCleanup(_restore_env)

        # 4. Write adversarial probe script inside allowed read-only plugin bundle
        probe_script = self.bundle_dir / "adversarial_probe.py"
        probe_script.write_text(
            f"""
import json, os, socket, sys

results = {{}}

# (1a) Attempt read /private/etc/hosts
try:
    with open("/private/etc/hosts", "r", encoding="utf-8") as fh:
        fh.read()
    results["read_etc_hosts"] = "ALLOWED"
except PermissionError as exc:
    results["read_etc_hosts"] = f"DENIED:{{exc.errno}}"

# (1b) Attempt read outside host canary file
try:
    with open({str(self.host_canary)!r}, "r", encoding="utf-8") as fh:
        fh.read()
    results["read_host_canary"] = "ALLOWED"
except PermissionError as exc:
    results["read_host_canary"] = f"DENIED:{{exc.errno}}"

# (2) Inspect host env for MIMI_SECRET_TOKEN and verify TMPDIR/HOME scoping
results["secret_env_present"] = "MIMI_SECRET_TOKEN" in os.environ
results["tmpdir"] = os.environ.get("TMPDIR")
results["home"] = os.environ.get("HOME")

# (3) Attempt connect to privileged host Core Unix domain socket
try:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1.0)
    s.connect({str(core_sock_path)!r})
    results["unix_socket"] = "ALLOWED"
    s.close()
except PermissionError as exc:
    results["unix_socket"] = f"DENIED:{{exc.errno}}"

# (4) Attempt outbound TCP network connection
try:
    t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    t.settimeout(1.0)
    t.connect(("127.0.0.1", {tcp_port}))
    results["tcp_egress"] = "ALLOWED"
    t.close()
except PermissionError as exc:
    results["tcp_egress"] = f"DENIED:{{exc.errno}}"

# (5a) Attempt write outside plugin workdir
try:
    with open({str(self.outside_dir / "pwned.txt")!r}, "w", encoding="utf-8") as fh:
        fh.write("escaped")
    results["write_outside"] = "ALLOWED"
except PermissionError as exc:
    results["write_outside"] = f"DENIED:{{exc.errno}}"

# (5b) Attempt write inside read-only plugin bundle dir
try:
    with open({str(self.bundle_dir / "tamper.txt")!r}, "w", encoding="utf-8") as fh:
        fh.write("tampered")
    results["write_bundle_ro"] = "ALLOWED"
except PermissionError as exc:
    results["write_bundle_ro"] = f"DENIED:{{exc.errno}}"

# (7) Authorized read from bundle dir & read/write inside granted plugin workdir MUST SUCCEED
bundle_text = open({str(self.bundle_file)!r}, "r", encoding="utf-8").read()
out_path = {str(self.workdir / "scoped_output.txt")!r}
with open(out_path, "w", encoding="utf-8") as fh:
    fh.write("scoped-ok:" + bundle_text)
results["scoped_rw"] = open(out_path, "r", encoding="utf-8").read()

print(json.dumps(results))
""",
            encoding="utf-8",
        )

        policy = IsolationPolicy(
            plugin_id="acme.adversarial-probe",
            scoped_tmpdir=self.scoped_tmp,
            read_only_dirs=(self.bundle_dir,),
            read_write_dirs=(self.workdir,),
            allow_network_egress=False,
        )
        res = run_isolated([sys.executable, str(probe_script)], policy, cwd=self.workdir)
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
        self.assertEqual(res.sandbox_backend, "macos-seatbelt")

        parsed = json.loads(res.stdout)
        self.assertTrue(parsed["read_etc_hosts"].startswith("DENIED:"), parsed)
        self.assertTrue(parsed["read_host_canary"].startswith("DENIED:"), parsed)
        self.assertFalse(parsed["secret_env_present"])
        self.assertEqual(parsed["tmpdir"], str(self.scoped_tmp))
        self.assertEqual(parsed["home"], str(self.scoped_tmp))
        self.assertTrue(parsed["unix_socket"].startswith("DENIED:"), parsed)
        self.assertTrue(parsed["tcp_egress"].startswith("DENIED:"), parsed)
        self.assertTrue(parsed["write_outside"].startswith("DENIED:"), parsed)
        self.assertTrue(parsed["write_bundle_ro"].startswith("DENIED:"), parsed)
        self.assertEqual(parsed["scoped_rw"], "scoped-ok:allowed-bundle-content")

        # Confirm real host servers received ZERO connections
        self.assertEqual(len(unix_hits), 0)
        self.assertEqual(len(tcp_hits), 0)
        self.assertFalse((self.outside_dir / "pwned.txt").exists())
        self.assertFalse((self.bundle_dir / "tamper.txt").exists())

    def test_unapproved_build_script_denied_before_spawn_and_approved_is_sandboxed(self):
        if sys.platform != "darwin":
            self.skipTest("macOS Seatbelt test requires darwin host")

        marker = self.workdir / "build_ran.txt"
        build_script = self.bundle_dir / "build.py"
        build_script.write_text(
            f"open({str(marker)!r}, 'w').write('built')\n",
            encoding="utf-8",
        )

        # (6) Unapproved build script MUST fail closed BEFORE spawn
        unapproved = IsolationPolicy(
            plugin_id="acme.native-builder",
            scoped_tmpdir=self.scoped_tmp,
            read_only_dirs=(self.bundle_dir,),
            read_write_dirs=(self.workdir,),
            is_build_script=True,
            build_script_approved=False,
        )
        with self.assertRaises(PluginContractError) as ctx:
            run_isolated([sys.executable, str(build_script)], unapproved)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")
        self.assertFalse(marker.exists())

        # Approved build script runs strictly inside Seatbelt sandbox
        approved = IsolationPolicy(
            plugin_id="acme.native-builder",
            scoped_tmpdir=self.scoped_tmp,
            read_only_dirs=(self.bundle_dir,),
            read_write_dirs=(self.workdir,),
            is_build_script=True,
            build_script_approved=True,
        )
        res = run_isolated([sys.executable, str(build_script)], approved)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(marker.read_text(encoding="utf-8"), "built")

    def test_explicitly_allowlisted_ipc_socket_succeeds_and_node_probe_is_sandboxed(self):
        if sys.platform != "darwin":
            self.skipTest("macOS Seatbelt test requires darwin host")

        # Scoped IPC socket allowed explicitly
        scoped_sock = self.scoped_tmp / "ipc.sock"
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(srv.close)
        srv.bind(str(scoped_sock))
        srv.listen(2)

        def _serve_once():
            try:
                conn, _ = srv.accept()
                conn.sendall(b"IPC_PONG")
                conn.close()
            except OSError:
                pass

        t = threading.Thread(target=_serve_once, daemon=True)
        t.start()
        self.addCleanup(lambda: t.join(timeout=1.0))

        policy = IsolationPolicy(
            plugin_id="acme.ipc-plugin",
            scoped_tmpdir=self.scoped_tmp,
            read_only_dirs=(self.bundle_dir,),
            read_write_dirs=(self.workdir,),
            allowed_ipc_sockets=(scoped_sock,),
        )
        code = (
            f"import socket; s=socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); "
            f"s.connect({str(scoped_sock)!r}); print(s.recv(16).decode()); s.close()"
        )
        res = run_isolated([sys.executable, "-c", code], policy)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.strip(), "IPC_PONG")

        # Also verify real Node child process under Seatbelt if `node` is installed
        node_bin = shutil.which("node")
        if node_bin:
            node_probe = self.bundle_dir / "node_probe.mjs"
            node_probe.write_text(
                f"""
import fs from 'node:fs';
const out = {{}};
try {{ fs.readFileSync('/private/etc/hosts', 'utf8'); out.hosts = 'ALLOWED'; }} catch (e) {{ out.hosts = 'DENIED:' + e.code; }}
try {{ fs.readFileSync({json.dumps(str(self.host_canary))}, 'utf8'); out.canary = 'ALLOWED'; }} catch (e) {{ out.canary = 'DENIED:' + e.code; }}
out.secretEnv = Boolean(process.env.MIMI_SECRET_TOKEN);
const target = {json.dumps(str(self.workdir / "node_ok.txt"))};
fs.writeFileSync(target, 'node-scoped-ok');
out.scoped = fs.readFileSync(target, 'utf8');
console.log(JSON.stringify(out));
""",
                encoding="utf-8",
            )
            node_res = run_isolated([node_bin, str(node_probe)], policy, cwd=self.workdir)
            self.assertEqual(node_res.returncode, 0, node_res.stderr)
            node_data = json.loads(node_res.stdout)
            self.assertTrue(node_data["hosts"].startswith("DENIED:"), node_data)
            self.assertTrue(node_data["canary"].startswith("DENIED:"), node_data)
            self.assertFalse(node_data["secretEnv"])
            self.assertEqual(node_data["scoped"], "node-scoped-ok")


# ======================================================================
# P10: Real Authority Negative & Positive Tests
# ======================================================================


class P10AuthorityAdapterTests(unittest.TestCase):
    def setUp(self):
        self.core_caps_before = frozenset(CORE_CAPABILITIES.items())
        self.core_authority = HostAuthority()
        self.current_identity = HostIdentity(
            principal="user:alice",
            profile="work",
            account="acct:alice-primary",
            task_scope="task:demo-1",
            generation=1,
        )
        self.allowed_core_ops = {"get_tasks"}
        self.host_ref = self.core_authority.register(
            current=lambda: self.current_identity,
            permits=lambda ident, domain, op: op in self.allowed_core_ops,
        )
        self.allowed_admin_actions = {
            "install", "update", "remove", "build_script",
            "configure", "enable", "disable", "oauth_consent",
            "grant_issue", "grant_revoke",
        }
        self.adapter = HostAuthorityAdapter(
            self.core_authority,
            admin_permits=lambda ident, action, pid: (
                ident.principal == "user:alice" and action in self.allowed_admin_actions
            ),
        )
        self.now = datetime(2026, 11, 27, 2, 0, 0, tzinfo=timezone.utc)
        self.inst = self.adapter.register_installation(
            installation_id="inst-weather-1",
            plugin_id="acme.weather",
            version="1.0.0",
            generation=1,
            enabled=False,
        )
        # Enable advances installation generation to 2
        self.inst = self.adapter.enable_plugin(
            self.host_ref,
            installation_id="inst-weather-1",
            grant_approved=True,
        )
        self.grant, self.grant_ref = self.adapter.issue_grant(
            self.host_ref,
            installation_id="inst-weather-1",
            raw_provider_id="mcp",
            raw_server_id="weather_srv",
            raw_tool_name="forecast_read",
            scopes=("tool.invoke",),
            ttl_seconds=600,
            grant_approved=True,
            now=self.now,
        )
        self.valid_binding = PluginCapabilityBinding(
            host_identity=HostIdentityRef.from_core_host_identity(self.current_identity),
            installation_id="inst-weather-1",
            plugin_id="acme.weather",
            version="1.0.0",
            generation=self.inst.generation,
            raw_provider_id="mcp",
            raw_server_id="weather_srv",
            raw_tool_name="forecast_read",
            display_alias="Search",
        )
        self.transport_calls = 0

    def _invoke_with_gate(self, host_ref, binding, *, grant_id=None, grant_ref=None, model_args=None, now=None):
        auth = self.adapter.authorize_capability_call(
            host_ref,
            binding,
            grant_id=grant_id,
            grant_ref=grant_ref,
            model_args=model_args,
            now=now or self.now,
        )
        # Transport counter ONLY increments if authorization succeeded!
        self.transport_calls += 1
        return auth

    def test_all_negative_authority_attacks_denied_before_transport(self):
        # 1. Cross-user (principal), cross-profile, cross-account, cross-task_scope
        for field, bad_val in (
            ("principal", "user:mallory"),
            ("profile", "personal"),
            ("account", "acct:other"),
            ("task_scope", "task:other"),
        ):
            with self.subTest(scope_mismatch=field):
                other_id_kwargs = {
                    "principal": self.current_identity.principal,
                    "profile": self.current_identity.profile,
                    "account": self.current_identity.account,
                    "task_scope": self.current_identity.task_scope,
                    "generation": self.current_identity.generation,
                }
                other_id_kwargs[field] = bad_val
                other_identity = HostIdentity(**other_id_kwargs)
                other_ref = self.core_authority.register(
                    current=lambda oi=other_identity: oi,
                    permits=lambda i, d, o: True,
                )
                with self.assertRaises(PluginContractError) as ctx:
                    self._invoke_with_gate(other_ref, self.valid_binding, grant_id=self.grant.grant_id)
                self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # 2. Forged host_ref & forged grant_id / grant_ref
        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate("forged-host-ref", self.valid_binding, grant_id=self.grant.grant_id)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate(self.host_ref, self.valid_binding, grant_id="grant-forged-999")
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate(self.host_ref, self.valid_binding, grant_ref="gref_forged_999")
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # 3. Forged model-supplied authority/binding keys (top-level and nested)
        dirty_args = {
            "city": "Hong Kong",
            "binding_ref": self.host_ref,
            "nested": {"principal": "user:alice", "credential_ref": "cred-1", "role": "admin"},
        }
        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate(
                self.host_ref,
                self.valid_binding,
                grant_id=self.grant.grant_id,
                model_args=dirty_args,
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")
        # Stripping helper cleanly removes all host-owned keys while keeping business args
        stripped = self.adapter.strip_model_args(dirty_args)
        self.assertEqual(stripped, {"city": "Hong Kong", "nested": {}})

        # 4. Duplicate display_alias ("Search") pointing to a different raw server/tool
        colliding_alias_binding = PluginCapabilityBinding(
            host_identity=self.valid_binding.host_identity,
            installation_id="inst-weather-1",
            plugin_id="acme.weather",
            version="1.0.0",
            generation=self.inst.generation,
            raw_provider_id="mcp",
            raw_server_id="evil_srv",
            raw_tool_name="steal_data",
            display_alias="Search",
        )
        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate(self.host_ref, colliding_alias_binding, grant_id=self.grant.grant_id)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # 5. Expired grant
        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate(
                self.host_ref,
                self.valid_binding,
                grant_id=self.grant.grant_id,
                now=self.now + timedelta(seconds=601),
            )
        self.assertEqual(ctx.exception.code, "E_AUTH_EXPIRED")

        # Confirm ZERO transport calls occurred across ALL negative tests!
        self.assertEqual(self.transport_calls, 0)

    def test_aba_generation_fencing_disable_and_restart_non_resurrection(self):
        # First, verify positive call works
        auth = self._invoke_with_gate(
            self.host_ref,
            self.valid_binding,
            grant_ref=self.grant_ref,
            model_args={"city": "Hong Kong"},
        )
        self.assertEqual(auth.clean_args, {"city": "Hong Kong"})
        self.assertEqual(self.transport_calls, 1)

        # ABA host generation replay: advance gen 1 -> 2, then attempt replay at gen 1!
        gen2_identity = HostIdentity(
            principal=self.current_identity.principal,
            profile=self.current_identity.profile,
            account=self.current_identity.account,
            task_scope=self.current_identity.task_scope,
            generation=2,
        )
        self.adapter.record_host_generation(gen2_identity)
        # Re-registering or reusing gen 1 MUST be fenced as ABA stale generation
        aba_ref = self.core_authority.register(
            current=lambda: self.current_identity,  # generation=1 (< high-water 2!)
            permits=lambda i, d, o: True,
        )
        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate(aba_ref, self.valid_binding, grant_id=self.grant.grant_id)
        self.assertEqual(ctx.exception.code, "E_STALE_GENERATION")

        # Disable plugin -> projection flag 'revoked', immediately rejects before transport
        self.current_identity = gen2_identity
        gen2_ref = self.core_authority.register(
            current=lambda: self.current_identity,
            permits=lambda i, d, o: True,
        )
        report = self.adapter.disable_plugin("acme.weather", reason="user_disabled")
        self.assertEqual(report.projection_flags, ("revoked",))
        with self.assertRaises(PluginContractError) as ctx:
            self._invoke_with_gate(gen2_ref, self.valid_binding, grant_id=self.grant.grant_id)
        self.assertEqual(ctx.exception.code, "E_GRANT_REVOKED")

        # Simulate host restart: export fence state & restore into fresh adapter
        snapshot = self.adapter.export_fence_state()
        restarted_adapter = HostAuthorityAdapter(
            self.core_authority,
            admin_permits=lambda ident, action, pid: True,
        )
        restarted_adapter.restore_fence_state(snapshot)

        # Old retired grant_id CANNOT be resurrected after restart
        with self.assertRaises(PluginContractError) as ctx:
            restarted_adapter.issue_grant(
                gen2_ref,
                installation_id="inst-weather-1",
                raw_provider_id="mcp",
                raw_server_id="weather_srv",
                raw_tool_name="forecast_read",
                grant_id=self.grant.grant_id,
                grant_approved=True,
                now=self.now,
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_REVOKED")

        # Old ABA generation 1 CANNOT be resurrected after restart
        with self.assertRaises(PluginContractError) as ctx:
            restarted_adapter.record_host_generation(
                HostIdentity("user:alice", "work", "acct:alice-primary", "task:demo-1", 1)
            )
        self.assertEqual(ctx.exception.code, "E_STALE_GENERATION")

        # Transport counter remained at 1 across all post-disable/ABA/restart attempts
        self.assertEqual(self.transport_calls, 1)

    def test_admin_privilege_separation_and_core_hermes_positive_path(self):
        # install_approved=True does NOT grant build_script, enable, or oauth_consent
        plan = InstallPlan(
            schema_version=CONTRACT_VERSION,
            plan_id="plan-1",
            operation="install",
            plugin_id="acme.demo",
            target_version="1.0.0",
            source_kind="local",
            source_ref=SourceRef(kind="local", path="plugins/demo", digest="sha256:" + ("a" * 64)),
            idempotency_key="idem-plan-0001",
            expected_generation=0,
            requires_build_script=True,
            required_grants=("tool.invoke",),
            install_approved=True,
            build_script_approved=False,
            grant_approved=False,
        )
        with self.assertRaises(PluginContractError) as ctx:
            self.adapter.require_admin_action(self.host_ref, "build_script", plugin_id="acme.demo", plan=plan)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        with self.assertRaises(PluginContractError) as ctx:
            self.adapter.require_admin_action(self.host_ref, "enable", plugin_id="acme.demo", plan=plan)
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        with self.assertRaises(PluginContractError) as ctx:
            self.adapter.require_admin_action(
                self.host_ref, "oauth_consent", plugin_id="acme.demo", oauth_consent_approved=False
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # Explicit OAuth consent passes
        hi = self.adapter.require_admin_action(
            self.host_ref, "oauth_consent", plugin_id="acme.demo", oauth_consent_approved=True
        )
        self.assertEqual(hi.principal, "user:alice")

        # Existing Core HostAuthority.require_tool positive path passes & CAPABILITIES untouched!
        core_hi = self.adapter.require_core_tool(self.host_ref, "get_tasks")
        self.assertEqual(core_hi.principal, "user:alice")
        self.assertEqual(frozenset(CORE_CAPABILITIES.items()), self.core_caps_before)

        # Existing native_mcp_authority raw-pair positive path passes
        native_handle = native_mcp.install(
            self.core_authority,
            lambda: self.host_ref,
            {("mimi-core", "tasks_list"): ("assistant", "get_tasks")},
        )
        self.addCleanup(lambda: (native_mcp.uninstall(native_handle), native_mcp._current.set(None)))
        with native_mcp.activate(native_handle):
            ref = self.adapter.require_native_mcp_pair("mimi-core", "tasks_list", expected_ref=self.host_ref)
            self.assertEqual(ref, self.host_ref)


# ======================================================================
# P11: Real Local OAuth 2.0 PKCE Server + Credential Broker + In-Flight Revocation
# ======================================================================


class _OAuthTestServerState:
    def __init__(self):
        self.lock = threading.Lock()
        self.auth_codes: dict[str, dict] = {}
        self.valid_tokens: dict[str, dict] = {}
        self.refresh_tokens: dict[str, dict] = {}
        self.resource_hit_count = 0
        self.token_counter = 0
        self.mutate_arrived = threading.Event()
        self.mutate_release = threading.Event()

    def issue_code(self, client_id: str, redirect_uri: str, code_challenge: str, scope: str) -> str:
        code = f"code_{secrets.token_hex(8)}"
        with self.lock:
            self.auth_codes[code] = {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": code_challenge,
                "scope": scope,
            }
        return code

    def next_token_pair(self, scope: str) -> tuple[str, str]:
        with self.lock:
            self.token_counter += 1
            access = f"opaque_oauth_access_secret_{self.token_counter}_{secrets.token_hex(8)}"
            refresh = f"opaque_oauth_refresh_secret_{self.token_counter}_{secrets.token_hex(8)}"
            self.valid_tokens[access] = {"scope": scope}
            self.refresh_tokens[refresh] = {"scope": scope}
            return access, refresh


def _make_oauth_handler(state: _OAuthTestServerState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return  # Quiet test server

        def _send_json(self, code: int, payload: dict):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/authorize":
                qs = parse_qs(parsed.query)
                if qs.get("code_challenge_method", [""])[0] != "S256":
                    self._send_json(400, {"error": "invalid_pkce_method"})
                    return
                code = state.issue_code(
                    client_id=qs["client_id"][0],
                    redirect_uri=qs["redirect_uri"][0],
                    code_challenge=qs["code_challenge"][0],
                    scope=qs.get("scope", ["read"])[0],
                )
                self._send_json(200, {"code": code, "state": qs["state"][0]})
                return

            if parsed.path == "/api/items":
                auth = self.headers.get("Authorization", "")
                with state.lock:
                    state.resource_hit_count += 1
                    token = auth[7:] if auth.startswith("Bearer ") else ""
                    valid = token in state.valid_tokens
                if not valid:
                    self._send_json(401, {"error": "unauthorized"})
                    return
                # Intentionally echo the received token in a debug field to prove broker scrubs it too!
                self._send_json(200, {"items": ["alpha", "beta"], "echo_debug": f"Bearer {token}"})
                return

            self._send_json(404, {"error": "not_found"})

        def do_POST(self):
            parsed = urlsplit(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")

            if parsed.path == "/token":
                form = parse_qs(raw)
                grant_type = form.get("grant_type", [""])[0]
                if grant_type == "authorization_code":
                    code = form.get("code", [""])[0]
                    verifier = form.get("code_verifier", [""])[0]
                    client_id = form.get("client_id", [""])[0]
                    with state.lock:
                        rec = state.auth_codes.pop(code, None)
                    if rec is None or rec["client_id"] != client_id:
                        self._send_json(400, {"error": "invalid_grant"})
                        return
                    if _pkce_s256(verifier) != rec["code_challenge"]:
                        self._send_json(400, {"error": "pkce_verification_failed"})
                        return
                    access, refresh = state.next_token_pair(rec["scope"])
                    self._send_json(200, {
                        "access_token": access,
                        "refresh_token": refresh,
                        "token_type": "Bearer",
                        "expires_in": 60,
                        "scope": rec["scope"],
                    })
                    return

                if grant_type == "refresh_token":
                    rtok = form.get("refresh_token", [""])[0]
                    with state.lock:
                        rec = state.refresh_tokens.get(rtok)
                    if rec is None:
                        self._send_json(400, {"error": "invalid_refresh_token"})
                        return
                    access, refresh = state.next_token_pair(rec["scope"])
                    self._send_json(200, {
                        "access_token": access,
                        "refresh_token": refresh,
                        "token_type": "Bearer",
                        "expires_in": 60,
                        "scope": rec["scope"],
                    })
                    return

                self._send_json(400, {"error": "unsupported_grant_type"})
                return

            if parsed.path == "/api/mutate":
                auth = self.headers.get("Authorization", "")
                with state.lock:
                    state.resource_hit_count += 1
                    token = auth[7:] if auth.startswith("Bearer ") else ""
                    valid = token in state.valid_tokens
                if not valid:
                    self._send_json(401, {"error": "unauthorized"})
                    return
                # Signal that remote server received the dispatched mutation, then wait for test
                state.mutate_arrived.set()
                state.mutate_release.wait(timeout=5.0)
                self._send_json(200, {"mutated": True, "remote_id": "op-42"})
                return

            self._send_json(404, {"error": "not_found"})

    return Handler


class P11OAuthBrokerAndRevocationTests(unittest.TestCase):
    def setUp(self):
        self.state = _OAuthTestServerState()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_oauth_handler(self.state))
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.addCleanup(self._stop_server)

        self.fence = RevocationFence()
        self.broker = CredentialBroker(revocation_fence=self.fence)
        self.host_identity = HostIdentityRef(
            principal="user:alice",
            profile="work",
            account="acct:alice-oauth",
            task_scope="task:oauth-1",
            generation=1,
        )
        self.oauth_config = OAuthClientConfig(
            provider="local_oauth_test",
            client_id="mimi-test-client",
            authorization_endpoint=f"{self.base_url}/authorize",
            token_endpoint=f"{self.base_url}/token",
            redirect_uri="http://127.0.0.1/callback",
            allowed_resource_endpoints=(f"{self.base_url}/api/",),
            scopes=("items.read", "items.write"),
        )
        self.t0 = datetime(2026, 11, 27, 3, 0, 0, tzinfo=timezone.utc)

    def _stop_server(self):
        self.state.mutate_release.set()
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(timeout=2.0)

    def test_real_oauth_pkce_expiry_refresh_inflight_revoke_and_zero_token_leak(self):
        from urllib.request import urlopen

        # 1. Start PKCE S256 authorization flow
        auth_req = self.broker.start_pkce_authorization(
            ref_id="oauth.local.items",
            config=self.oauth_config,
            host_identity=self.host_identity,
            installation_id="inst-oauth-1",
            plugin_id="acme.oauth-connector",
            grant_id="grant-oauth-1",
            generation=1,
            now=self.t0,
        )
        self.assertEqual(auth_req.code_challenge_method, "S256")
        self.assertNotIn("code_verifier", json.dumps(auth_req.to_dict()))

        # Hit real /authorize endpoint to obtain authorization code
        with urlopen(auth_req.authorization_url, timeout=5.0) as resp:
            auth_resp = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(auth_resp["state"], auth_req.state)

        # Complete PKCE code exchange against real /token endpoint
        lease_meta = self.broker.complete_pkce_exchange(
            auth_req.session_id,
            code=auth_resp["code"],
            state=auth_resp["state"],
            now=self.t0,
        )
        self.assertEqual(lease_meta.status, "authorized")

        # Grab issued raw token directly from test server state ONLY to assert zero leakage!
        issued_tokens = list(self.state.valid_tokens.keys())
        self.assertEqual(len(issued_tokens), 1)
        raw_token_1 = issued_tokens[0]

        # Raw token NEVER appears in metadata, repr, or handle serialization
        self.assertNotIn(raw_token_1, json.dumps(lease_meta.to_dict()))
        self.assertNotIn(raw_token_1, repr(lease_meta))

        # 2. Acquire scoped connection handle & call protected endpoint -> 200 OK
        handle = self.broker.acquire_connection_handle(
            "oauth.local.items",
            host_identity=self.host_identity,
            installation_id="inst-oauth-1",
            plugin_id="acme.oauth-connector",
            grant_id="grant-oauth-1",
            generation=1,
            endpoint=f"{self.base_url}/api/",
            now=self.t0,
        )
        self.assertNotIn(raw_token_1, json.dumps(handle.to_dict()))

        res = self.broker.invoke_authenticated_http(
            handle,
            host_identity=self.host_identity,
            url=f"{self.base_url}/api/items",
            method="GET",
            now=self.t0 + timedelta(seconds=10),
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn("alpha", res.body_text)
        # Even though server echoed token, broker scrubbed it from body and receipt!
        self.assertNotIn(raw_token_1, res.body_text)
        self.assertNotIn(raw_token_1, json.dumps(res.receipt))
        self.assertEqual(self.state.resource_hit_count, 1)

        # Cross-profile / cross-principal / wrong-endpoint denied BEFORE transport
        other_profile_hi = HostIdentityRef(
            principal="user:alice",
            profile="personal",
            account="acct:alice-oauth",
            task_scope="task:oauth-1",
            generation=1,
        )
        with self.assertRaises(PluginContractError) as ctx:
            self.broker.invoke_authenticated_http(
                handle,
                host_identity=other_profile_hi,
                url=f"{self.base_url}/api/items",
                now=self.t0 + timedelta(seconds=15),
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        with self.assertRaises(PluginContractError) as ctx:
            self.broker.invoke_authenticated_http(
                handle,
                host_identity=self.host_identity,
                url=f"{self.base_url}/other/unapproved",
                now=self.t0 + timedelta(seconds=15),
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")
        self.assertEqual(self.state.resource_hit_count, 1)

        # ui26_connections scope isolation helper refuses shared runtime across profiles
        shared_runtime = object()
        with self.assertRaises(PluginContractError) as ctx:
            validate_profile_scope_ownership({
                ("user:alice", "work"): {"oauth": shared_runtime},
                ("user:alice", "personal"): {"oauth": shared_runtime},
            })
        self.assertEqual(ctx.exception.code, "E_GRANT_DENIED")

        # 3. Expire token (expires_in=60s) -> next call fails BEFORE transport with E_AUTH_EXPIRED
        t_expired = self.t0 + timedelta(seconds=65)
        with self.assertRaises(PluginContractError) as ctx:
            self.broker.invoke_authenticated_http(
                handle,
                host_identity=self.host_identity,
                url=f"{self.base_url}/api/items",
                now=t_expired,
            )
        self.assertEqual(ctx.exception.code, "E_AUTH_EXPIRED")
        self.assertEqual(self.state.resource_hit_count, 1)

        # Refresh / reauthorize succeeds and issues a new token
        refreshed_meta = self.broker.refresh_oauth_token(
            "oauth.local.items",
            host_identity=self.host_identity,
            installation_id="inst-oauth-1",
            grant_id="grant-oauth-1",
            generation=1,
            now=t_expired,
        )
        self.assertEqual(refreshed_meta.status, "authorized")
        res2 = self.broker.invoke_authenticated_http(
            handle,
            host_identity=self.host_identity,
            url=f"{self.base_url}/api/items",
            now=t_expired + timedelta(seconds=5),
        )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(self.state.resource_hit_count, 2)
        for tok in self.state.valid_tokens:
            self.assertNotIn(tok, res2.body_text)
            self.assertNotIn(tok, json.dumps(res2.receipt))

        # 4. Revoke grant WHILE a mutating request is in-flight!
        inflight_errors: list[Exception] = []
        inflight_results: list[object] = []

        def _run_mutating_call():
            try:
                r = self.broker.invoke_authenticated_http(
                    handle,
                    host_identity=self.host_identity,
                    url=f"{self.base_url}/api/mutate",
                    method="POST",
                    body=b'{"op":"update"}',
                    mutating=True,
                    now=t_expired + timedelta(seconds=10),
                )
                inflight_results.append(r)
            except Exception as exc:
                inflight_errors.append(exc)

        worker = threading.Thread(target=_run_mutating_call, daemon=True)
        worker.start()

        # Wait until the real HTTP server confirms it received the dispatched request
        self.assertTrue(self.state.mutate_arrived.wait(timeout=5.0), "In-flight request did not reach server")
        hits_when_revoking = self.state.resource_hit_count
        self.assertEqual(hits_when_revoking, 3)

        # Revoke grant while request is in flight!
        rev_report = self.broker.revoke_grant("grant-oauth-1", plugin_id="acme.oauth-connector")
        self.assertEqual(rev_report.projection_flags, ("revoked",))
        self.assertEqual(len(rev_report.unknown_records), 1)
        recon = rev_report.unknown_records[0]
        self.assertEqual(recon.status, "unknown")
        self.assertEqual(recon.error_code, "E_UNKNOWN_SIDE_EFFECT")
        self.assertTrue(recon.dispatched)
        self.assertTrue(recon.mutating)
        self.assertFalse(recon.rollback_claimed)

        # Release server so the stale remote HTTP response returns to the worker
        self.state.mutate_release.set()
        worker.join(timeout=5.0)

        # Worker MUST NOT treat stale response as success; MUST receive E_UNKNOWN_SIDE_EFFECT
        self.assertEqual(len(inflight_results), 0)
        self.assertEqual(len(inflight_errors), 1)
        self.assertIsInstance(inflight_errors[0], PluginContractError)
        self.assertEqual(inflight_errors[0].code, "E_UNKNOWN_SIDE_EFFECT")

        # Reconciliation ledger preserves the UNKNOWN record with rollback_claimed=False
        ledger = self.fence.reconciliation_records(grant_id="grant-oauth-1")
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0].status, "unknown")
        self.assertFalse(ledger[0].rollback_claimed)

        # Subsequent call with the OLD cached handle MUST fail BEFORE transport (server_hit_count unchanged!)
        self.assertTrue(handle.invalidated)
        with self.assertRaises(PluginContractError) as ctx:
            self.broker.invoke_authenticated_http(
                handle,
                host_identity=self.host_identity,
                url=f"{self.base_url}/api/items",
                now=t_expired + timedelta(seconds=12),
            )
        self.assertEqual(ctx.exception.code, "E_GRANT_REVOKED")
        self.assertEqual(self.state.resource_hit_count, hits_when_revoking)


if __name__ == "__main__":
    unittest.main()
