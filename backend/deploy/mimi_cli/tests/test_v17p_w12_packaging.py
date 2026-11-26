"""V17P-W12 Clean Packaging, Extracted CLI E2E, Interrupted Upgrade/Rollback & Privacy Tests.

Covers acceptance gates P01, P19, P20:
1. Clean distribution extraction via `.github/scripts/check_public_extract.py` to an isolated temp dir,
   offline `python -m deploy.mimi_cli install`, and end-to-end extracted CLI plugin operations
   (`status`, `install`, `configure`, `grant`, `enable`, `probe`, `run`, `update`, `rollback`, `remove`)
   running strictly from the extracted artifact outside the repo checkout.
2. Interrupted upgrade (stale dead-PID transaction marker + drifted pointer) and failed health probe
   upgrade on the extracted artifact -> atomic rollback restores the previous active version cleanly
   with zero orphan processes, zero leftover staging dirs, and user domain data preserved.
3. Privacy scan on all files listed in `payload.py` under `adapters/plugin_gateway/` and
   `runtime/plugin-host/` (plus W12 packaging deliverables) confirming zero private repo paths,
   zero developer home paths, zero secrets, and zero dev history leaks.
4. Regression assertion that existing `deploy/mimi_cli/tests/test_public_extract.py` passes cleanly.
"""
from __future__ import annotations

import errno
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

from deploy.mimi_cli.config import safe_path
from deploy.mimi_cli.payload import DISTRIBUTION_FILES

REPO_ROOT = Path(__file__).resolve().parents[3]
EXTRACT_SCRIPT = REPO_ROOT / ".github/scripts/check_public_extract.py"

_extract_spec = importlib.util.spec_from_file_location("v17p_w12_public_extract", EXTRACT_SCRIPT)
assert _extract_spec is not None and _extract_spec.loader is not None
public_extract = importlib.util.module_from_spec(_extract_spec)
_extract_spec.loader.exec_module(public_extract)


def _pid_alive(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


def _write_local_mcp_plugin_package(
    pkg_dir: Path,
    *,
    name: str,
    version: str,
    server_tag: str,
    broken_probe: bool = False,
) -> Path:
    """Create a self-contained offline local plugin package with a real stdio JSON-RPC MCP server."""
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.json").write_text(
        json.dumps(
            {
                "name": name,
                "version": version,
                "description": f"Offline W12 test plugin {name}@{version}",
                "main": "server.py",
                "engines": {"dsh": ">=0.2.0-alpha.0"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if broken_probe:
        server_src = textwrap.dedent(
            """
            import sys
            sys.stderr.write("simulated broken health probe in v2.0.0\\n")
            sys.exit(42)
            """
        ).strip() + "\n"
    else:
        server_src = textwrap.dedent(
            f"""
            import json
            import os
            import sys

            VERSION = {version!r}
            TAG = {server_tag!r}

            def send(obj):
                sys.stdout.buffer.write((json.dumps(obj, separators=(",", ":")) + "\\n").encode("utf-8"))
                sys.stdout.buffer.flush()

            TOOLS = [
                {{
                    "name": "pkg_echo",
                    "description": f"Echo tool for {{TAG}}@{{VERSION}}",
                    "inputSchema": {{
                        "type": "object",
                        "properties": {{"text": {{"type": "string"}}}},
                        "required": ["text"],
                        "additionalProperties": False,
                    }},
                }}
            ]

            for raw_line in sys.stdin.buffer:
                line = raw_line.decode("utf-8").strip()
                if not line:
                    continue
                msg = json.loads(line)
                method = msg.get("method")
                req_id = msg.get("id")
                params = msg.get("params") or {{}}
                if req_id is None:
                    continue
                if method == "initialize":
                    send({{
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {{
                            "protocolVersion": "2025-06-18",
                            "serverInfo": {{"name": TAG, "version": VERSION}},
                            "capabilities": {{"tools": {{}}}},
                        }},
                    }})
                elif method == "tools/list":
                    send({{"jsonrpc": "2.0", "id": req_id, "result": {{"tools": TOOLS}}}})
                elif method == "resources/list":
                    send({{"jsonrpc": "2.0", "id": req_id, "result": {{"resources": []}}}})
                elif method == "tools/call":
                    tname = params.get("name")
                    targs = params.get("arguments") or {{}}
                    if tname == "pkg_echo":
                        text = str(targs.get("text", ""))
                        send({{
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {{
                                "content": [{{"type": "text", "text": f"{{TAG}}@{{VERSION}}:{{text}}"}}],
                                "structuredContent": {{
                                    "tag": TAG,
                                    "version": VERSION,
                                    "text": text,
                                    "server_pid": os.getpid(),
                                }},
                            }},
                        }})
                    else:
                        send({{"jsonrpc": "2.0", "id": req_id, "error": {{"code": -32601, "message": "unknown tool"}}}})
                else:
                    send({{"jsonrpc": "2.0", "id": req_id, "error": {{"code": -32601, "message": "method not found"}}}})
            """
        ).strip() + "\n"

    server_path = pkg_dir / "server.py"
    server_path.write_text(server_src, encoding="utf-8")
    return server_path


class TestV17PW12CleanPackagingAndRollback(unittest.TestCase):
    def setUp(self) -> None:
        tmp_parent = "/private/tmp" if Path("/private/tmp").is_dir() else tempfile.gettempdir()
        self._tmp = tempfile.TemporaryDirectory(prefix="v17p-w12-pkg-", dir=tmp_parent)
        self.addCleanup(self._tmp.cleanup)
        self.base = safe_path(Path(self._tmp.name).resolve())
        self.node_bin = shutil.which("node")
        self.assertIsNotNone(self.node_bin, "Node.js runtime binary must be available on PATH")

    def _offline_env(self, *, pythonpath: str, home: Path) -> dict[str, str]:
        node_dir = str(Path(self.node_bin).resolve().parent)
        return {
            "PATH": f"{node_dir}:/usr/bin:/bin",
            "HOME": str(home),
            "HERMES_HOME": str(home),
            "TMPDIR": str(self.base),
            "LANG": "en_US.UTF-8",
            "NO_COLOR": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "HERMES_ENABLE_PROJECT_PLUGINS": "0",
            "PYTHONPATH": pythonpath,
            # Poison proxy env vars so any accidental external network fetch fails closed
            "http_proxy": "http://127.0.0.1:1",
            "https_proxy": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "",
        }

    def _extract_and_install_offline(self, label: str) -> tuple[Path, Path, Path]:
        """Extract clean artifact via check_public_extract.py and run offline `mimi_cli install`."""
        extracted = self.base / f"{label}-extracted"
        installed = self.base / f"{label}-installed"
        home = self.base / f"{label}-home"
        home.mkdir(mode=0o700)

        res = public_extract.extract_payload(REPO_ROOT, extracted, profile="synthetic")
        self.assertEqual(res["state"], "extracted", res)

        desired_cfg = self.base / f"{label}-desired.json"
        desired_cfg.write_text(
            json.dumps(
                {
                    "version": 1,
                    "profile": "synthetic",
                    "timezone": "UTC",
                    "model": {
                        "provider": "synthetic",
                        "model": "synthetic",
                        "credential_ref": {"file": str(self.base / "absent-provider.json"), "key": "api_key"},
                    },
                    "lark": {"enabled": False},
                    "google_accounts": [],
                    "memory": {
                        "owner_ref": "synthetic-owner",
                        "owner_user_id": "synthetic-user",
                        "bindings": {"work": {"scope": "work:synthetic", "read": True, "write": True}},
                    },
                    "search_backend": "disabled",
                    "packs": [],
                }
            ),
            encoding="utf-8",
        )

        extract_pp = os.pathsep.join((str(extracted / "core"), str(extracted)))
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "deploy.mimi_cli", "install", "--root", str(installed), "--config", str(desired_cfg)],
            cwd=home,
            env=self._offline_env(pythonpath=extract_pp, home=home),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        install_out = json.loads(proc.stdout)
        self.assertEqual(install_out["state"], "prepared", install_out)
        return extracted, installed, home

    def _run_installed_cli(self, installed: Path, home: Path, cli_args: list[str], *, expect_rc: int | None = 0) -> dict:
        app_root = installed / "app"
        app_pp = os.pathsep.join((str(app_root / "core"), str(app_root)))
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "deploy.mimi_cli", *cli_args],
            cwd=home,
            env=self._offline_env(pythonpath=app_pp, home=home),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if expect_rc is not None:
            self.assertEqual(proc.returncode, expect_rc, f"CLI {cli_args} failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        return json.loads(proc.stdout)

    # ------------------------------------------------------------------
    # 1. Clean extraction -> offline install -> extracted CLI E2E lifecycle
    # ------------------------------------------------------------------

    def test_01_clean_extract_offline_install_and_extracted_cli_plugin_lifecycle(self) -> None:
        _, installed, home = self._extract_and_install_offline("e2e")
        app_root = installed / "app"
        app_pp = os.pathsep.join((str(app_root / "core"), str(app_root)))

        # Confirm every plugin gateway & CLI module resolves strictly inside extracted installed app (never repo checkout!)
        origin_proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                textwrap.dedent(
                    """
                    import importlib, json
                    from pathlib import Path
                    mods = (
                        "deploy.mimi_cli.__main__",
                        "adapters.plugin_gateway.gateway",
                        "adapters.plugin_gateway.cli_surface",
                        "adapters.plugin_gateway.ipc_bridge",
                    )
                    print(json.dumps({m: str(Path(importlib.import_module(m).__file__).resolve()) for m in mods}))
                    """
                ),
            ],
            cwd=home,
            env=self._offline_env(pythonpath=app_pp, home=home),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(origin_proc.returncode, 0, origin_proc.stdout + origin_proc.stderr)
        origins = json.loads(origin_proc.stdout)
        for mod_name, mod_path in origins.items():
            resolved = Path(mod_path).resolve()
            self.assertTrue(resolved.is_relative_to(app_root.resolve()), f"{mod_name} resolved outside extracted app: {resolved}")
            self.assertFalse(resolved.is_relative_to(REPO_ROOT.resolve()), f"{mod_name} leaked repo checkout: {resolved}")

        # Prepare offline local v1.0.0 and v2.0.0 plugin packages
        pkg_v1 = self.base / "fixture-echo-v1"
        pkg_v2 = self.base / "fixture-echo-v2"
        server_v1 = _write_local_mcp_plugin_package(pkg_v1, name="w12-echo-plugin", version="1.0.0", server_tag="w12-mcp")
        _write_local_mcp_plugin_package(pkg_v2, name="w12-echo-plugin", version="2.0.0", server_tag="w12-mcp")

        plugin_state = self.base / "plugin-state-cli"
        plugin_id = "w12.echo-plugin"

        # A. Subprocess `python -m deploy.mimi_cli plugins --root <tmp> status`
        st0 = self._run_installed_cli(installed, home, ["plugins", "--root", str(plugin_state), "status"])
        self.assertEqual(st0["contract_version"], "v17p-plugin-contract/1")
        self.assertEqual(st0["plugins"], [])

        # B. Subprocess `install` -> `configure` -> `enable` -> `probe` -> `update` -> `rollback` -> `remove`
        inst_res = self._run_installed_cli(
            installed,
            home,
            [
                "plugins",
                "--root",
                str(plugin_state),
                "install",
                "--plugin-id",
                plugin_id,
                "--spec",
                str(pkg_v1),
                "--install-approved",
                "--config-json",
                json.dumps(
                    {
                        "runtime_kind": "mcp",
                        "raw_provider_id": "mcp",
                        "raw_server_id": plugin_id,
                        "transport": "stdio",
                        "command": [sys.executable, "-u", str(server_v1)],
                    }
                ),
            ],
        )
        self.assertTrue(inst_res["result"]["applied"])
        self.assertEqual(inst_res["status"]["package_state"], "installed_disabled")
        self.assertEqual(inst_res["status"]["runtime_state"], "stopped")
        self.assertEqual(inst_res["status"]["active_version"], "1.0.0")

        en_res = self._run_installed_cli(
            installed,
            home,
            ["plugins", "--root", str(plugin_state), "enable", plugin_id, "--grant-approved"],
        )
        self.assertTrue(en_res["enabled"])
        self.assertEqual(en_res["status"]["runtime_state"], "stopped")

        probe_res = self._run_installed_cli(
            installed,
            home,
            ["plugins", "--root", str(plugin_state), "probe", plugin_id],
        )
        # Cold-start CLI subprocesses never auto-grant capability invocations; full live probe+run is verified in section C below.
        self.assertFalse(probe_res["healthy"], probe_res)
        self.assertEqual((probe_res.get("error") or {}).get("code"), "E_GRANT_DENIED", probe_res)

        upd_res = self._run_installed_cli(
            installed,
            home,
            [
                "plugins",
                "--root",
                str(plugin_state),
                "update",
                "--plugin-id",
                plugin_id,
                "--spec",
                str(pkg_v2),
                "--install-approved",
            ],
        )
        self.assertTrue(upd_res["result"]["applied"])
        self.assertEqual(upd_res["status"]["active_version"], "2.0.0")
        self.assertEqual(upd_res["status"]["rollback_version"], "1.0.0")

        rb_res = self._run_installed_cli(
            installed,
            home,
            ["plugins", "--root", str(plugin_state), "rollback", plugin_id],
        )
        self.assertTrue(rb_res["result"]["applied"])
        self.assertEqual(rb_res["status"]["active_version"], "1.0.0")

        rm_res = self._run_installed_cli(
            installed,
            home,
            ["plugins", "--root", str(plugin_state), "remove", plugin_id, "--install-approved"],
        )
        self.assertTrue(rm_res["result"]["applied"])
        self.assertFalse(rm_res["status"]["installed"])

        # C. Full in-session extracted CLI dispatch (`install` -> `grant` -> `enable` -> `probe` -> `run` -> `update` -> `rollback` -> `remove`)
        #    exercising live `run` (real stdio MCP tool execution) from the extracted artifact outside repo checkout!
        e2e_state = self.base / "plugin-state-session"
        session_script = textwrap.dedent(
            """
            import json, os, sys
            from pathlib import Path
            from adapters.plugin_gateway.cli_surface import handle_cli_command
            from adapters.plugin_gateway.gateway import UnifiedPluginGateway

            state_root = Path(os.environ["W12_STATE_ROOT"])
            pkg_v1 = os.environ["W12_PKG_V1"]
            pkg_v2 = os.environ["W12_PKG_V2"]
            server_v1 = os.environ["W12_SERVER_V1"]
            pid = "w12.session-echo"
            identity = {
                "authenticated": True,
                "principal": "owner",
                "profile": "synthetic",
                "account": "local",
            }
            gw = UnifiedPluginGateway(state_root=state_root)
            try:
                assert Path(gw.installer.cli_path).resolve().is_relative_to(Path(os.environ["W12_APP_ROOT"]).resolve())
                s0 = handle_cli_command(gw, identity, ["status"])
                inst = handle_cli_command(gw, identity, [
                    "install", "--plugin-id", pid, "--spec", pkg_v1, "--install-approved",
                    "--config-json", json.dumps({
                        "runtime_kind": "mcp",
                        "raw_provider_id": "mcp",
                        "raw_server_id": pid,
                        "transport": "stdio",
                        "command": [sys.executable, "-u", server_v1],
                    }),
                ])
                gr = handle_cli_command(gw, identity, ["grant", pid, "--tool", "pkg_echo", "--grant-approved"])
                en = handle_cli_command(gw, identity, ["enable", pid, "--grant-approved"])
                pr = handle_cli_command(gw, identity, ["probe", pid])
                run = handle_cli_command(gw, identity, [
                    "run", "--plugin-id", pid, "--tool", "pkg_echo",
                    "--args-json", json.dumps({"text": "extracted-clean-run"}),
                ])
                upd = handle_cli_command(gw, identity, [
                    "update", "--plugin-id", pid, "--spec", pkg_v2, "--install-approved",
                ])
                rb = handle_cli_command(gw, identity, ["rollback", pid])
                rm = handle_cli_command(gw, identity, ["remove", pid, "--install-approved"])
                st_end = handle_cli_command(gw, identity, ["status"])
                run_res = run["result"]
                run_data = run_res.get("data") or {}
                run_structured = run_data.get("structured") or run_data.get("structuredContent") or run_data
                print(json.dumps({
                    "s0_plugins": s0["plugins"],
                    "installed_version": inst["status"]["active_version"],
                    "grant_count": len(gr["grants"]),
                    "enabled": en["enabled"],
                    "probe_ready": pr["ready"],
                    "probe_healthy": pr["healthy"],
                    "run_ok": run_res["status"] == "ok" and run_res["transport_ok"] is True,
                    "run_structured": run_structured,
                    "updated_version": upd["status"]["active_version"],
                    "rolled_back_version": rb["status"]["active_version"],
                    "removed_installed": rm["status"]["installed"],
                    "end_plugins": st_end["plugins"],
                }))
            finally:
                gw.shutdown()
            """
        )
        session_env = self._offline_env(pythonpath=app_pp, home=home)
        session_env.update(
            {
                "W12_STATE_ROOT": str(e2e_state),
                "W12_PKG_V1": str(pkg_v1),
                "W12_PKG_V2": str(pkg_v2),
                "W12_SERVER_V1": str(server_v1),
                "W12_APP_ROOT": str(app_root),
            }
        )
        sess_proc = subprocess.run(
            [sys.executable, "-B", "-c", session_script],
            cwd=home,
            env=session_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(sess_proc.returncode, 0, sess_proc.stdout + sess_proc.stderr)
        out = json.loads(sess_proc.stdout)
        self.assertEqual(out["s0_plugins"], [])
        self.assertEqual(out["installed_version"], "1.0.0")
        self.assertEqual(out["grant_count"], 1)
        self.assertTrue(out["enabled"])
        self.assertTrue(out["probe_ready"])
        self.assertTrue(out["probe_healthy"])
        self.assertTrue(out["run_ok"])
        self.assertEqual(out["run_structured"]["version"], "1.0.0")
        self.assertEqual(out["run_structured"]["text"], "extracted-clean-run")
        self.assertEqual(out["updated_version"], "2.0.0")
        self.assertEqual(out["rolled_back_version"], "1.0.0")
        self.assertFalse(out["removed_installed"])
        self.assertEqual(out["end_plugins"], [])

        # Confirm stdio MCP server child exited cleanly (zero orphan processes)
        mcp_pid = out["run_structured"].get("server_pid")
        self.assertIsInstance(mcp_pid, int)
        self.assertFalse(_pid_alive(mcp_pid), f"Orphan stdio MCP process left running: pid={mcp_pid}")

        # Confirm zero shadow SQLite DB files created under plugin state roots
        for root_dir in (plugin_state, e2e_state):
            for p in root_dir.rglob("*"):
                if p.is_file():
                    self.assertFalse(
                        p.name.lower().endswith((".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")),
                        f"Forbidden shadow SQLite file created: {p}",
                    )

    # ------------------------------------------------------------------
    # 2. Interrupted upgrade & failed health probe -> atomic rollback
    # ------------------------------------------------------------------

    def test_02_interrupted_upgrade_and_failed_health_probe_atomic_rollback(self) -> None:
        _, installed, home = self._extract_and_install_offline("rollback")
        app_root = installed / "app"
        app_pp = os.pathsep.join((str(app_root / "core"), str(app_root)))
        installer_cli = app_root / "runtime/plugin-host/installer/cli.mjs"
        self.assertTrue(installer_cli.is_file())

        pkg_v1 = self.base / "rb-pkg-v1"
        pkg_v2_broken = self.base / "rb-pkg-v2-broken"
        server_v1 = _write_local_mcp_plugin_package(pkg_v1, name="w12-rb-plugin", version="1.0.0", server_tag="rb-good")
        server_v2_broken = _write_local_mcp_plugin_package(
            pkg_v2_broken, name="w12-rb-plugin", version="2.0.0", server_tag="rb-broken", broken_probe=True
        )

        state_root = self.base / "rb-state"
        plugin_id = "w12.rb-plugin"

        # Install v1.0.0 and preserve a user domain artifact
        inst = self._run_installed_cli(
            installed,
            home,
            [
                "plugins",
                "--root",
                str(state_root),
                "install",
                "--plugin-id",
                plugin_id,
                "--spec",
                str(pkg_v1),
                "--install-approved",
                "--config-json",
                json.dumps(
                    {
                        "runtime_kind": "mcp",
                        "raw_provider_id": "mcp",
                        "raw_server_id": plugin_id,
                        "transport": "stdio",
                        "command": [sys.executable, "-u", str(server_v1)],
                    }
                ),
            ],
        )
        self.assertEqual(inst["status"]["active_version"], "1.0.0")

        domain_artifact = state_root / "plugins" / "domain" / plugin_id / "user-artifact.json"
        domain_artifact.parent.mkdir(parents=True, exist_ok=True)
        domain_artifact.write_text('{"keep":"user-data"}\n', encoding="utf-8")

        # Scenario A: Simulate interrupted upgrade mid-flight (dead PID txn marker + orphan stage dir + drifted symlink)
        staging_dir = state_root / "plugins" / "staging"
        orphan_stage = staging_dir / "stage-deadbeef01"
        orphan_stage.mkdir(parents=True, exist_ok=True)
        (orphan_stage / "partial.tmp").write_text("partial-write", encoding="utf-8")
        partial_pkg_v2 = state_root / "plugins" / "packages" / plugin_id / "2.0.0"
        partial_pkg_v2.mkdir(parents=True, exist_ok=True)
        (partial_pkg_v2 / "corrupt.tmp").write_text("incomplete", encoding="utf-8")

        # Drift active symlink to incomplete 2.0.0 before crash
        active_link = state_root / "plugins" / "active" / plugin_id
        if active_link.exists() or active_link.is_symlink():
            active_link.unlink()
        active_link.symlink_to(f"../packages/{plugin_id}/2.0.0")

        dead_pid = 999999
        while _pid_alive(dead_pid):
            dead_pid += 1
        marker_path = staging_dir / "txn-stage-deadbeef01.json"
        marker_path.write_text(
            json.dumps(
                {
                    "schema_version": "v17p-installer-txn/1",
                    "stage_id": "stage-deadbeef01",
                    "plugin_id": plugin_id,
                    "operation": "update",
                    "plan_id": "plan-interrupted-1",
                    "plan_digest": "0" * 64,
                    "idempotency_key": "idem-interrupted-1",
                    "expected_generation": 1,
                    "target_version": "2.0.0",
                    "previous_version": "1.0.0",
                    "previous_package_state": "installed_disabled",
                    "stage_dir": str(orphan_stage),
                    "marker_path": str(marker_path),
                    "phase": "staging",
                    "owner_pid": dead_pid,
                    "started_at": "2026-11-27T00:00:00Z",
                }
            ),
            encoding="utf-8",
        )

        # Trigger cold-restart reconciliation using the EXTRACTED installer CLI
        reconcile_proc = subprocess.run(
            [
                self.node_bin,
                str(installer_cli),
                "--request-json",
                json.dumps({"action": "reconcile", "stateRoot": str(state_root)}),
            ],
            cwd=home,
            env=self._offline_env(pythonpath=app_pp, home=home),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(reconcile_proc.returncode, 0, reconcile_proc.stdout + reconcile_proc.stderr)
        rec_out = json.loads(reconcile_proc.stdout)
        self.assertTrue(rec_out["ok"], rec_out)
        self.assertEqual(os.readlink(active_link), f"../packages/{plugin_id}/1.0.0")
        self.assertFalse(orphan_stage.exists(), "Orphan staging dir must be removed")
        self.assertFalse(marker_path.exists(), "Dead-PID txn marker must be removed")
        self.assertFalse(partial_pkg_v2.exists(), "Partial candidate package dir must be removed")
        self.assertEqual(domain_artifact.read_text(encoding="utf-8"), '{"keep":"user-data"}\n')

        # Scenario B: Failed health probe during upgrade in extracted artifact -> atomic rollback restores v1.0.0 cleanly!
        # Part B1: Extracted Node installer applyUpdate with failing healthProbe atomically aborts & restores v1.0.0
        node_probe_fail_script = textwrap.dedent(
            f"""
            import assert from 'node:assert/strict';
            import fs from 'node:fs';
            import {{ planUpdate, applyUpdate }} from {json.dumps(str(app_root / 'runtime/plugin-host/installer/index.mjs'))};

            const stateRoot = {json.dumps(str(state_root))};
            const planned = await planUpdate({{
              plugin_id: {json.dumps(plugin_id)},
              spec: {json.dumps(str(pkg_v2_broken))},
              install_approved: true,
            }}, {{ stateRoot }});

            let failedCode = null;
            try {{
              await applyUpdate(planned.plan, {{
                stateRoot,
                healthProbe: async () => ({{ ok: false, reason: 'simulated_v2_health_probe_failure' }}),
              }});
            }} catch (err) {{
              failedCode = err?.code ?? String(err);
            }}
            assert.equal(failedCode, 'E_HEALTH_FAILED');
            const activeTarget = fs.readlinkSync({json.dumps(str(active_link))});
            assert.equal(activeTarget, '../packages/{plugin_id}/1.0.0');
            const stateDoc = JSON.parse(fs.readFileSync({json.dumps(str(state_root / 'plugins/state.json'))}, 'utf8'));
            assert.equal(stateDoc.installations[{json.dumps(plugin_id)}].active_version, '1.0.0');
            const leftovers = fs.readdirSync({json.dumps(str(staging_dir))}).filter(
              (n) => n.startsWith('stage-') || n.startsWith('txn-')
            );
            assert.deepEqual(leftovers, []);
            assert.equal(fs.existsSync({json.dumps(str(partial_pkg_v2))}), false);
            console.log(JSON.stringify({{ ok: true, failedCode, activeTarget }}));
            """
        )
        b1_proc = subprocess.run(
            [self.node_bin, "--input-type=module", "-e", node_probe_fail_script],
            cwd=home,
            env=self._offline_env(pythonpath=app_pp, home=home),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(b1_proc.returncode, 0, b1_proc.stdout + b1_proc.stderr)
        self.assertTrue(json.loads(b1_proc.stdout)["ok"])

        # Part B2: Gateway-level upgrade to broken v2.0.0 -> live probe fails -> explicit rollback restores v1.0.0 & v1.0.0 runs cleanly!
        gw_rb_script = textwrap.dedent(
            """
            import json, os, sys
            from pathlib import Path
            from adapters.plugin_gateway.cli_surface import handle_cli_command
            from adapters.plugin_gateway.gateway import UnifiedPluginGateway

            state_root = Path(os.environ["W12_STATE_ROOT"])
            pid = os.environ["W12_PID"]
            pkg_v2 = os.environ["W12_PKG_V2"]
            server_v1 = os.environ["W12_SERVER_V1"]
            server_v2 = os.environ["W12_SERVER_V2"]
            identity = {"authenticated": True, "principal": "owner", "profile": "synthetic", "account": "local"}

            gw = UnifiedPluginGateway(state_root=state_root)
            try:
                upd = handle_cli_command(gw, identity, [
                    "update", "--plugin-id", pid, "--spec", pkg_v2, "--install-approved",
                    "--config-json", json.dumps({
                        "runtime_kind": "mcp",
                        "raw_provider_id": "mcp",
                        "raw_server_id": pid,
                        "transport": "stdio",
                        "command": [sys.executable, "-u", server_v2],
                    }),
                ])
                en_v2 = handle_cli_command(gw, identity, ["enable", pid, "--grant-approved"])
                probe_v2 = handle_cli_command(gw, identity, ["probe", pid])

                # v2 health probe failed -> rollback to v1.0.0, restore v1 config, grant, enable, probe & run!
                rb = handle_cli_command(gw, identity, ["rollback", pid])
                cfg = handle_cli_command(gw, identity, [
                    "configure", pid,
                    "--config-json", json.dumps({
                        "runtime_kind": "mcp",
                        "raw_provider_id": "mcp",
                        "raw_server_id": pid,
                        "transport": "stdio",
                        "command": [sys.executable, "-u", server_v1],
                    }),
                ])
                gr = handle_cli_command(gw, identity, ["grant", pid, "--tool", "pkg_echo", "--grant-approved"])
                en_v1 = handle_cli_command(gw, identity, ["enable", pid, "--grant-approved"])
                probe_v1 = handle_cli_command(gw, identity, ["probe", pid])
                run_v1 = handle_cli_command(gw, identity, [
                    "run", "--plugin-id", pid, "--tool", "pkg_echo",
                    "--args-json", json.dumps({"text": "post-rollback-ok"}),
                ])
                run_v1_res = run_v1["result"]
                run_v1_data = run_v1_res.get("data") or {}
                run_v1_structured = run_v1_data.get("structured") or run_v1_data.get("structuredContent") or run_v1_data
                print(json.dumps({
                    "v2_version": upd["status"]["active_version"],
                    "v2_probe_healthy": probe_v2["healthy"],
                    "v2_probe_ready": probe_v2["ready"],
                    "rb_version": rb["status"]["active_version"],
                    "v1_probe_ready": probe_v1["ready"],
                    "v1_run_ok": run_v1_res["status"] == "ok" and run_v1_res["transport_ok"] is True,
                    "v1_run_data": run_v1_structured,
                }))
            finally:
                gw.shutdown()
            """
        )
        gw_env = self._offline_env(pythonpath=app_pp, home=home)
        gw_env.update(
            {
                "W12_STATE_ROOT": str(state_root),
                "W12_PID": plugin_id,
                "W12_PKG_V2": str(pkg_v2_broken),
                "W12_SERVER_V1": str(server_v1),
                "W12_SERVER_V2": str(server_v2_broken),
            }
        )
        b2_proc = subprocess.run(
            [sys.executable, "-B", "-c", gw_rb_script],
            cwd=home,
            env=gw_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(b2_proc.returncode, 0, b2_proc.stdout + b2_proc.stderr)
        b2 = json.loads(b2_proc.stdout)
        self.assertEqual(b2["v2_version"], "2.0.0")
        self.assertFalse(b2["v2_probe_healthy"])
        self.assertFalse(b2["v2_probe_ready"])
        self.assertEqual(b2["rb_version"], "1.0.0")
        self.assertTrue(b2["v1_probe_ready"])
        self.assertTrue(b2["v1_run_ok"])
        self.assertEqual(b2["v1_run_data"]["version"], "1.0.0")
        self.assertEqual(b2["v1_run_data"]["text"], "post-rollback-ok")

        # Zero orphan processes, zero staging leftovers, user domain artifact intact
        self.assertFalse(_pid_alive(b2["v1_run_data"]["server_pid"]))
        self.assertEqual(os.readlink(active_link), f"../packages/{plugin_id}/1.0.0")
        self.assertEqual(
            [p.name for p in staging_dir.iterdir() if p.name.startswith(("stage-", "txn-"))],
            [],
        )
        self.assertEqual(domain_artifact.read_text(encoding="utf-8"), '{"keep":"user-data"}\n')

    # ------------------------------------------------------------------
    # 3. Privacy scan on payload.py plugin files + W12 deliverables
    # ------------------------------------------------------------------

    def test_03_privacy_scan_on_plugin_payload_and_w12_packaging_files(self) -> None:
        plugin_payload_paths = [
            rel
            for rel in DISTRIBUTION_FILES
            if rel.startswith(("adapters/plugin_gateway/", "runtime/plugin-host/"))
        ]
        self.assertGreaterEqual(len(plugin_payload_paths), 90)

        w12_new_paths = [
            "runtime/plugin-host/package.json",
            "runtime/plugin-host/package-lock.json",
            "runtime/plugin-host/THIRD_PARTY_NOTICES.md",
            "runtime/plugin-host/packaging/generate_artifacts.mjs",
            "runtime/plugin-host/packaging/sbom.cdx.json",
            "runtime/plugin-host/packaging/COMPATIBILITY_MATRIX.json",
        ]
        all_targets = sorted(set(plugin_payload_paths) | set(w12_new_paths))

        privacy_rules = (
            ("private_repo_owner", re.compile(rb"mor765504-gif", re.IGNORECASE)),
            ("developer_home_path", re.compile(rb"/Users/[A-Za-z0-9_.-]+/")),
            ("private_key", re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
            (
                "credential_token",
                re.compile(
                    rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{50,}|AKIA[A-Z0-9]{16}|xox[baprs]-[A-Za-z0-9-]{20,})\b"
                ),
            ),
            (
                "literal_secret",
                re.compile(
                    rb'''(?i)(?:api_key|app_secret|client_secret|access_token|refresh_token|password)\s*[=:]\s*["'][A-Za-z0-9+/=_-]{24,}["']'''
                ),
            ),
        )
        forbidden_parts = frozenset((".git", ".env", ".ssh", ".hermes", "secrets", "credentials.json", "session.json"))

        findings: list[tuple[str, str]] = []
        for rel in all_targets:
            full = REPO_ROOT / rel
            self.assertTrue(full.is_file(), f"Missing payload/packaging file: {rel}")
            parts = set(p.lower() for p in Path(rel).parts)
            self.assertFalse(parts & forbidden_parts, f"Forbidden private/history path component in {rel}")
            raw = full.read_bytes()
            for rule_name, rx in privacy_rules:
                if rx.search(raw):
                    findings.append((rel, rule_name))

        self.assertEqual(findings, [], f"Privacy scan violations found: {findings}")

    # ------------------------------------------------------------------
    # 4. Existing test_public_extract.py passes cleanly (untouched)
    # ------------------------------------------------------------------

    def test_04_existing_test_public_extract_passes_cleanly(self) -> None:
        env = dict(os.environ)
        env["TMPDIR"] = "/private/tmp" if Path("/private/tmp").is_dir() else tempfile.gettempdir()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = os.pathsep.join((str(REPO_ROOT / "core"), str(REPO_ROOT)))
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "deploy/mimi_cli/tests/test_public_extract.py", "-v"],
            cwd=REPO_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
