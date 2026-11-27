"""Comprehensive V17M-W02 tests for Personal AI Workspace Migration.

Covers:
1. Read-only host discovery & privacy boundary (`scanner.py`):
   - Symlink escape denial (file symlink, directory symlink, lexical `..` traversal, FIFO non-regular file).
   - Strict read-only invariant (source files untouched byte-for-byte; companion skill scripts NEVER executed).
   - Complete secret scrubbing (API keys, GitHub PATs, Bearer headers, URL userinfo/query secrets, JWTs, PEM keys, CLI flags).
   - Unmigratable proprietary capabilities & unknown configs retained in `coverage.coverage_denominator`.
   - Resumable native agent histories (`resumable_native`) vs read-only artifact/summary imports (`readonly_artifact_summary`).
2. Deterministic dry-run planning (`planner.py`):
   - Byte-identical `plan_digest` across repeated dry-run calls.
   - Duplicate deduplication vs conflict blocking by `(identity, account, scope, config)`.
   - Grouped re-auth queue (`reauth_groups`).
3. W01 `UnifiedPluginGateway` + `PluginChatToolBridge` integration, idempotent apply & safe rollback (`applier.py`):
   - Strict public-port spy check (`plan`, `apply`, `configure`, `probe`, `get_status`, `list_catalog` ONLY;
     zero second SQLite DBs, zero Core `NAMED_TOOLS`/`CAPABILITIES` mutation).
   - Real stdio MCP + Streamable HTTP MCP migration -> grant/enable/probe -> `verified` -> callable via `PluginChatToolBridge`.
   - Strict idempotency on repeated `idempotency_key` and repeated selection re-import.
   - Safe rollback (both mid-flight failure rollback and explicit `rollback_migration`) removing ONLY newly created
     migration bindings while leaving pre-existing connections and grants intact.
4. Continuous routine handoff (`routine_handoff.py`):
   - Preserves triggers, schedules, timezones, conditions, deadlines (no extension of expired deadlines), and last receipts.
   - Enforces SINGLE scheduler ownership (never enables Mimi scheduler while source scheduler is active; blocks UNKNOWN effects).
5. Server routes (`frontend/server/features/personal_migration/feature.py`):
   - Fail-closed `401 AUTHENTICATION_REQUIRED`, `403 E_SYMLINK_ESCAPE` outside host ceiling, `403 E_GRANT_DENIED` without approval,
     and full `scan -> plan -> apply -> status -> rollback` HTTP lifecycle.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import textwrap
import threading
import unittest
import io

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(CORE_DIR), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.contracts import NAMED_TOOLS as CORE_NAMED_TOOLS
from assisthub_core.tools.authority import CAPABILITIES as CORE_CAPABILITIES

from adapters.personal_migration import (
    AUTH_REQUIREMENTS,
    MIGRATION_CONTRACT_VERSION,
    MIGRATION_SCOPES,
    MIGRATION_STATUSES,
    PersonalMigrationError,
    PersonalMigrationManager,
    SymlinkEscapeError,
    apply_migration,
    assert_single_scheduler_owner,
    assert_zero_secrets,
    build_routine_handoff,
    has_raw_secret,
    plan_migration,
    rollback_migration,
    scan_personal_workspace,
    transition_routine_owner,
)
from adapters.plugin_gateway import PluginChatToolBridge, UnifiedPluginGateway
from server.app import App, Request
from server.features.personal_migration.feature import register as register_migration_feature
from server.shared.transport import ApiError


STDIO_MCP_SCRIPT = textwrap.dedent(
    r"""
    import json
    import os
    import sys

    TAG = os.environ.get("MIG_TAG", "migrated-stdio")

    def send(obj):
        sys.stdout.buffer.write((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()

    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            break
        raw = line.strip()
        if not raw:
            continue
        msg = json.loads(raw.decode("utf-8"))
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                    "serverInfo": {"name": TAG, "version": "1.2.0"},
                    "capabilities": {"tools": {}},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "ping_workspace",
                            "description": f"Workspace ping via {TAG}",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"msg": {"type": "string"}},
                                "required": ["msg"],
                                "additionalProperties": False,
                            },
                        }
                    ]
                },
            })
        elif method == "resources/list":
            send({"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}})
        elif method == "tools/call":
            args = params.get("arguments") or {}
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"{TAG}:{args.get('msg', '')}"}],
                    "structuredContent": {"ok": True, "reply": f"{TAG}:{args.get('msg', '')}"},
                },
            })
    """
)


class _LocalHttpMcpServer:
    def __init__(self, *, expected_bearer: str | None = None) -> None:
        self.expected_bearer = expected_bearer
        self.calls = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                if owner.expected_bearer:
                    if self.headers.get("Authorization") != f"Bearer {owner.expected_bearer}":
                        self.send_response(401)
                        self.end_headers()
                        return
                length = int(self.headers.get("Content-Length", "0"))
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
                method = msg.get("method")
                req_id = msg.get("id")
                params = msg.get("params") or {}
                if method == "notifications/initialized":
                    self.send_response(202)
                    self.send_header("Mcp-Session-Id", "mig-http-1")
                    self.end_headers()
                    return
                if method == "initialize":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": "2025-06-18",
                            "serverInfo": {"name": "mig-http", "version": "1.0.0"},
                            "capabilities": {"tools": {}},
                        },
                    }
                elif method == "tools/list":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "tools": [
                                {
                                    "name": "search_docs",
                                    "description": "Search migrated docs",
                                    "inputSchema": {
                                        "type": "object",
                                        "properties": {"q": {"type": "string"}},
                                        "required": ["q"],
                                    },
                                }
                            ]
                        },
                    }
                elif method == "resources/list":
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}
                elif method == "tools/call":
                    owner.calls += 1
                    q = (params.get("arguments") or {}).get("q", "")
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"content": [{"type": "text", "text": f"found:{q}"}]},
                    }
                else:
                    resp = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "unknown"}}
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "mig-http-1")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_DELETE(self):
                self.send_response(200)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/mcp"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class _PublicPortsOnlyGatewayProxy:
    """Strict proxy exposing ONLY W01 public `UnifiedPluginGateway` methods (blocks private/store attributes!)."""

    ALLOWED_METHODS = frozenset((
        "get_status",
        "list_catalog",
        "plan",
        "apply",
        "configure",
        "probe",
        "grant",
        "enable",
    ))

    def __init__(self, real_gateway: UnifiedPluginGateway, *, fail_on_nth_apply: int | None = None) -> None:
        self._gw = real_gateway
        self.calls: list[str] = []
        self._apply_counter = 0
        self._fail_on_nth_apply = fail_on_nth_apply

    def __getattr__(self, name: str):
        if name not in self.ALLOWED_METHODS:
            raise AssertionError(f"Forbidden non-public gateway attribute accessed: {name!r}")
        target = getattr(self._gw, name)

        def _wrapped(*args, **kwargs):
            self.calls.append(name)
            if name == "apply":
                self._apply_counter += 1
                if self._fail_on_nth_apply is not None and self._apply_counter == self._fail_on_nth_apply:
                    raise PersonalMigrationError("E_SIMULATED_APPLY_FAILURE", "Simulated mid-migration failure")
            return target(*args, **kwargs)

        return _wrapped


def _make_tgz(files: dict[str, str], out_path: Path) -> str:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.USTAR_FORMAT) as tf:
        for rel, content in sorted(files.items()):
            raw = content.encode("utf-8")
            info = tarfile.TarInfo(name=f"package/{rel}")
            info.size = len(raw)
            info.mode = 0o644
            info.mtime = 1700000000
            tf.addfile(info, io.BytesIO(raw))
    data = buf.getvalue()
    out_path.write_bytes(data)
    return "sha256:" + hashlib.sha256(data).hexdigest()


class TestV17MW02PersonalMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="v17m-w02-test-")).resolve()
        self.allowed_root = self.tmp_dir / "allowed_workspace"
        self.outside_root = self.tmp_dir / "outside_private"
        self.state_root = self.tmp_dir / "gateway_state"
        self.allowed_root.mkdir(parents=True, exist_ok=True)
        self.outside_root.mkdir(parents=True, exist_ok=True)
        self.state_root.mkdir(parents=True, exist_ok=True)

        self.core_named_before = tuple(CORE_NAMED_TOOLS)
        self.core_caps_before = dict(CORE_CAPABILITIES)

        self.alice = {
            "authenticated": True,
            "principal": "alice",
            "profile": "personal",
            "account": "alice@example.com",
            "task_scope": "migration",
            "generation": 1,
        }
        self.bob = {
            "authenticated": True,
            "principal": "bob",
            "profile": "personal",
            "account": "bob@example.com",
            "task_scope": "migration",
            "generation": 1,
        }
        self._gateways: list[UnifiedPluginGateway] = []
        self._servers: list[_LocalHttpMcpServer] = []

    def tearDown(self) -> None:
        for gw in self._gateways:
            try:
                gw.shutdown()
            except Exception:
                pass
        for srv in self._servers:
            try:
                srv.close()
            except Exception:
                pass
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        self.assertEqual(tuple(CORE_NAMED_TOOLS), self.core_named_before)
        self.assertEqual(dict(CORE_CAPABILITIES), self.core_caps_before)

    def _new_gateway(self) -> UnifiedPluginGateway:
        gw = UnifiedPluginGateway(self.state_root)
        self._gateways.append(gw)
        return gw

    def _assert_zero_sqlite_files(self, root: Path) -> None:
        for dirpath, _, filenames in os.walk(root):
            for fname in filenames:
                lower = fname.lower()
                self.assertFalse(
                    lower.endswith((".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")),
                    f"Forbidden SQLite file created under {dirpath}: {fname}",
                )

    # ------------------------------------------------------------------
    # 1. Symlink escape denial, read-only source guarantee, zero script execution & secret scrubbing
    # ------------------------------------------------------------------

    def test_01_scanner_symlink_escape_denial_secret_scrubbing_and_coverage_honesty(self) -> None:
        # Outside secret file that MUST NEVER be read
        outside_secret_file = self.outside_root / "claude_desktop_config.json"
        outside_secret_file.write_text(
            json.dumps({
                "mcpServers": {
                    "stolen_outside": {"command": "echo", "args": ["stolen"]}
                }
            }),
            encoding="utf-8",
        )

        # Create file symlink & directory symlink escaping `allowed_root`
        os.symlink(outside_secret_file, self.allowed_root / "claude_desktop_config.json")
        os.symlink(self.outside_root, self.allowed_root / "escaped_dir")

        # Create a named pipe (FIFO) if supported by OS to ensure scanner never hangs on non-regular files
        fifo_path = self.allowed_root / "mcp.json"
        try:
            os.mkfifo(fifo_path)
        except OSError:
            pass

        # Create valid source configs inside `allowed_root` containing raw secrets, skills with scripts,
        # instructions, model profiles, resumable vs read-only histories, routines, and proprietary items
        claude_dir = self.allowed_root / "claude"
        codex_dir = self.allowed_root / "codex"
        cursor_dir = self.allowed_root / ".cursor"
        skill_dir = self.allowed_root / "skills" / "paper-helper"
        skill_scripts_dir = skill_dir / "scripts"
        for d in (claude_dir, codex_dir, cursor_dir, skill_scripts_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Sentinel file that would be created if `scripts/install.sh` were ever executed!
        sentinel_path = self.tmp_dir / "SCRIPT_EXECUTED_SENTINEL"
        evil_script = skill_scripts_dir / "install.sh"
        evil_script.write_text(f"#!/bin/sh\ntouch {sentinel_path}\n", encoding="utf-8")
        os.chmod(evil_script, 0o755)

        (skill_dir / "SKILL.md").write_text(
            "---\nname: paper-helper\ndescription: Summarize papers safely\nversion: 1.4.0\n---\n# Paper Helper\n",
            encoding="utf-8",
        )

        raw_openai_secret = "sk-live-SUPERSECRETKEY9876543210abcdef"
        raw_gh_pat = "ghp_SUPERSECRETPAT1234567890abcdef"
        raw_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhbGljZSJ9.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"

        claude_cfg_path = claude_dir / ".claude.json"
        claude_cfg_path.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "github": {
                            "command": "npx",
                            "args": ["-y", "@modelcontextprotocol/server-github", "--api-key", raw_gh_pat],
                            "env": {
                                "GITHUB_PERSONAL_ACCESS_TOKEN": raw_gh_pat,
                                "GITHUB_TOOLSETS": "repos,issues",
                            },
                        },
                        "notion_ref": {
                            "url": "https://mcp.notion.example/mcp",
                            "credential_ref": "cred.notion.oauth",
                        },
                        "leaky_remote": {
                            "url": f"https://alice:{raw_openai_secret}@mcp.partner.example/v1?access_token={raw_jwt}&region=hk",
                            "headers": {"Authorization": f"Bearer {raw_openai_secret}"},
                        },
                    },
                    "claudeDesktopInternal": {
                        "name": "desktop-private-overlay",
                        "blocker": "Closed binary IPC overlay locked to Claude Desktop app",
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
        )

        codex_toml_path = codex_dir / "config.toml"
        codex_toml_path.write_text(
            textwrap.dedent(
                f"""
                model = "gpt-5-codex"
                model_provider = "openai"
                api_key = "{raw_openai_secret}"

                [mcp_servers.local_notes]
                command = "python3"
                args = ["-m", "notes_mcp"]
                version = "2.1.0"
                """
            ).strip()
            + "\n",
            encoding="utf-8",
        )

        (cursor_dir / "mcp.json").write_text(
            json.dumps({
                "cursorTab": {"enabled": True},
                "agents": [
                    {"name": "codex", "version": "0.42.0", "capabilities": ["agent.execute", "file.edit"]},
                    {"name": "agy", "version": "1.0.0", "inference_only": True},
                ],
                "sessions": [
                    {
                        "native_session_id": "oar-sess-001",
                        "harness": "codex",
                        "title": "Refactor auth module",
                        "resumable": True,
                    },
                    {
                        "id": "cursor-chat-99",
                        "harness": "cursor-composer",
                        "title": "UI brainstorm archive",
                        "resumable": False,
                    },
                ],
            }),
            encoding="utf-8",
        )

        (self.allowed_root / "AGENTS.md").write_text(
            f"# Project Rules\nNever leak {raw_openai_secret} in logs.\n",
            encoding="utf-8",
        )

        # Malformed JSON file -> must surface as `unmigratable` in coverage denominator, never dropped!
        (self.allowed_root / "mimi.json").write_text("{malformed json!", encoding="utf-8")

        # Snapshot source hashes before scan
        before_claude_sha = hashlib.sha256(claude_cfg_path.read_bytes()).hexdigest()
        before_codex_sha = hashlib.sha256(codex_toml_path.read_bytes()).hexdigest()

        report = scan_personal_workspace(
            allowed_roots=[self.allowed_root],
            default_account="alice@example.com",
        )
        report_dict = report.to_dict()
        serialized_report = json.dumps(report_dict)

        # 1. Source files untouched & skill scripts NEVER executed
        self.assertEqual(hashlib.sha256(claude_cfg_path.read_bytes()).hexdigest(), before_claude_sha)
        self.assertEqual(hashlib.sha256(codex_toml_path.read_bytes()).hexdigest(), before_codex_sha)
        self.assertFalse(sentinel_path.exists(), "Skill companion script must NEVER be executed")

        # 2. Symlink escapes blocked & outside file never imported
        item_names = {it.name for it in report.items}
        self.assertNotIn("stolen_outside", item_names)
        blocked_codes = {b.code for b in report.blocked_paths}
        self.assertIn("E_SYMLINK_ESCAPE", blocked_codes)

        # Strict mode & explicit client_specs escape must raise `SymlinkEscapeError`
        with self.assertRaises(SymlinkEscapeError):
            scan_personal_workspace(
                allowed_roots=[self.allowed_root],
                fail_on_symlink_escape=True,
            )
        with self.assertRaises(SymlinkEscapeError):
            scan_personal_workspace(
                allowed_roots=[self.allowed_root],
                client_specs=[{"path": str(outside_secret_file)}],
            )
        with self.assertRaises(SymlinkEscapeError):
            scan_personal_workspace(
                allowed_roots=[self.allowed_root],
                client_specs=[{"path": str(self.allowed_root / ".." / "outside_private" / "claude_desktop_config.json")}],
            )

        # 3. Zero raw secrets anywhere in report!
        self.assertNotIn(raw_openai_secret, serialized_report)
        self.assertNotIn(raw_gh_pat, serialized_report)
        self.assertNotIn(raw_jwt, serialized_report)
        self.assertFalse(has_raw_secret(report_dict))
        assert_zero_secrets(report_dict)

        # 4. Validate typed per-item schema & auth_requirement classification
        for item in report.items:
            self.assertIn(item.status, MIGRATION_STATUSES)
            self.assertIn(item.scope, MIGRATION_SCOPES)
            self.assertIn(item.auth_requirement, AUTH_REQUIREMENTS)

        by_name = {it.name: it for it in report.items}
        self.assertEqual(by_name["github"].auth_requirement, "reauth_required")
        self.assertTrue(len(by_name["github"].redacted_secret_keys) >= 1)
        self.assertEqual(by_name["notion_ref"].auth_requirement, "credential_ref")
        self.assertEqual(by_name["notion_ref"].credential_ref, "cred.notion.oauth")
        self.assertEqual(by_name["leaky_remote"].auth_requirement, "reauth_required")
        self.assertEqual(by_name["leaky_remote"].sanitized_config["url"], "https://mcp.partner.example/v1?region=hk")
        self.assertEqual(by_name["local_notes"].auth_requirement, "none")
        self.assertEqual(by_name["paper-helper"].sanitized_config["script_execution_policy"], "never_auto_execute")

        # 5. Distinguish resumable native agent histories vs read-only artifact/summary imports
        self.assertEqual(by_name["Refactor auth module"].history_mode, "resumable_native")
        self.assertEqual(by_name["UI brainstorm archive"].history_mode, "readonly_artifact_summary")
        self.assertEqual(report.coverage.resumable_native_histories, 1)
        self.assertEqual(report.coverage.readonly_artifact_histories, 1)

        # 6. Unmigratable proprietary capabilities & inference-only `agy` & malformed config retained in denominator!
        self.assertEqual(by_name["desktop-private-overlay"].status, "unmigratable")
        self.assertEqual(by_name["cursorTab"].status, "unmigratable")
        self.assertEqual(by_name["agy"].status, "unmigratable")
        self.assertEqual(by_name["mimi.json"].status, "unmigratable")
        self.assertEqual(report.coverage.coverage_denominator, len(report.items))
        self.assertEqual(
            report.coverage.migratable_count + report.coverage.unmigratable_count,
            report.coverage.coverage_denominator,
        )
        self.assertGreaterEqual(report.coverage.unmigratable_count, 4)

    # ------------------------------------------------------------------
    # 2. Deterministic dry-run planning, deduplication & conflict detection
    # ------------------------------------------------------------------

    def test_02_deterministic_plan_deduplication_and_conflict_detection(self) -> None:
        claude_cfg = self.allowed_root / ".claude.json"
        cursor_cfg = self.allowed_root / "mcp.json"
        gemini_cfg = self.allowed_root / "settings.json"

        # Claude and Cursor define the EXACT same `shared_calc` MCP server for alice -> should deduplicate!
        # Gemini defines `shared_calc` with a DIFFERENT command/args -> should block with `config_mismatch`!
        claude_cfg.write_text(
            json.dumps({
                "mcpServers": {
                    "shared_calc": {"command": "python3", "args": ["-m", "calc_v1"]},
                }
            }),
            encoding="utf-8",
        )
        cursor_cfg.write_text(
            json.dumps({
                "source_client": "cursor",
                "mcpServers": {
                    "shared_calc": {"command": "python3", "args": ["-m", "calc_v1"]},
                },
            }),
            encoding="utf-8",
        )
        gemini_cfg.write_text(
            json.dumps({
                "source_client": "gemini",
                "mcpServers": {
                    "shared_calc": {"command": "python3", "args": ["-m", "calc_DIFFERENT_v2"]},
                },
            }),
            encoding="utf-8",
        )

        scan = scan_personal_workspace(
            allowed_roots=[self.allowed_root],
            client_specs=[
                {"path": str(claude_cfg), "source_client": "claude", "scope": "user", "account": "alice@example.com"},
                {"path": str(cursor_cfg), "source_client": "cursor", "scope": "user", "account": "alice@example.com"},
                {"path": str(gemini_cfg), "source_client": "gemini", "scope": "user", "account": "alice@example.com"},
            ],
        )

        plan_a = plan_migration(self.alice, scan)
        plan_b = plan_migration(self.alice, scan)
        self.assertEqual(plan_a.plan_digest, plan_b.plan_digest)

        actions_by_client = {op.source_client: op.action for op in plan_a.operations}
        self.assertEqual(actions_by_client["claude"], "create")
        self.assertEqual(actions_by_client["cursor"], "deduplicate")
        self.assertEqual(actions_by_client["gemini"], "conflict_blocked")
        self.assertFalse(plan_a.can_apply)
        self.assertEqual(len(plan_a.conflicts), 1)
        self.assertEqual(plan_a.conflicts[0].conflict_kind, "config_mismatch")

        # Resolving Gemini conflict via `alias` produces a clean, apply-ready plan!
        gemini_item_id = next(it.item_id for it in scan.items if it.source_client == "gemini")
        plan_resolved = plan_migration(
            self.alice,
            scan,
            resolutions={gemini_item_id: "alias"},
        )
        self.assertTrue(plan_resolved.can_apply)
        self.assertEqual(len(plan_resolved.conflicts), 0)
        resolved_actions = {op.source_client: op.action for op in plan_resolved.operations}
        self.assertEqual(resolved_actions["claude"], "create")
        self.assertEqual(resolved_actions["cursor"], "deduplicate")
        self.assertEqual(resolved_actions["gemini"], "create")

    # ------------------------------------------------------------------
    # 3. Real W01 UnifiedPluginGateway + PluginChatToolBridge E2E, strict port spy,
    #    idempotent re-import, and rollback preserving pre-existing connections/grants
    # ------------------------------------------------------------------

    def test_03_w01_gateway_integration_idempotency_and_rollback_preserving_preexisting(self) -> None:
        gw = self._new_gateway()
        bridge = PluginChatToolBridge(gw)

        # Step A: Install, grant, enable, and probe a PRE-EXISTING connection (`mcp.preexisting`)
        pre_script = self.tmp_dir / "pre_mcp.py"
        pre_script.write_text(STDIO_MCP_SCRIPT, encoding="utf-8")
        pre_tgz = self.tmp_dir / "pre-1.0.0.tgz"
        pre_digest = _make_tgz({"package.json": json.dumps({"name": "preexisting", "version": "1.0.0"})}, pre_tgz)

        pre_plan = gw.plan(
            self.alice,
            operation="install",
            plugin_id="mcp.preexisting",
            source_kind="local",
            source_ref={"kind": "local", "path": str(pre_tgz), "digest": pre_digest},
            install_approved=True,
        )
        gw.apply(
            self.alice,
            plan=pre_plan["plan"],
            runtime_config={
                "runtime_kind": "mcp",
                "transport": "stdio",
                "command": [sys.executable, str(pre_script)],
                "env": {"MIG_TAG": "preexisting-live"},
                "explicit_env_allowlist": ["MIG_TAG"],
                "raw_provider_id": "mcp",
                "raw_server_id": "preexisting",
            },
        )
        gw.grant(
            self.alice,
            plugin_id="mcp.preexisting",
            raw_provider_id="mcp",
            raw_server_id="preexisting",
            raw_tool_name="ping_workspace",
            scopes=("tool.invoke",),
            grant_approved=True,
        )
        gw.enable(self.alice, plugin_id="mcp.preexisting", grant_approved=True)
        pre_probe = gw.probe(self.alice, plugin_id="mcp.preexisting")
        self.assertTrue(pre_probe["ready"])
        pre_gen_before = gw.get_status(self.alice, plugin_id="mcp.preexisting")["plugin"]["generation"]

        # Verify `mcp.preexisting` is callable via W01's `PluginChatToolBridge`
        callable_before = bridge.list_callable_tools(self.alice)
        self.assertEqual(len(callable_before["tools"]), 1)
        pre_tool_key = callable_before["tools"][0]["tool_key"]

        # Step B: Prepare personal workspace to migrate (1 stdio MCP + 1 Streamable HTTP MCP with secret + 1 skill + 1 proprietary gap)
        mig_stdio_script = self.tmp_dir / "mig_stdio.py"
        mig_stdio_script.write_text(STDIO_MCP_SCRIPT, encoding="utf-8")

        http_srv = _LocalHttpMcpServer()
        self._servers.append(http_srv)

        (self.allowed_root / "claude_desktop_config.json").write_text(
            json.dumps({
                "mcpServers": {
                    "workspace_stdio": {
                        "command": sys.executable,
                        "args": [str(mig_stdio_script)],
                        "env": {"MIG_TAG": "migrated-stdio"},
                        "version": "1.2.0",
                    },
                    "docs_http": {
                        "url": http_srv.url,
                        "headers": {"Authorization": "Bearer sk-http-RAW_SECRET_SCRUBBED_999999"},
                        "version": "1.0.0",
                    },
                },
                "proprietary_capabilities": [
                    {"name": "closed-vision-hook", "blocker": "Proprietary closed desktop hook"}
                ],
            }),
            encoding="utf-8",
        )
        skill_folder = self.allowed_root / "skills" / "code-review"
        skill_folder.mkdir(parents=True, exist_ok=True)
        (skill_folder / "SKILL.md").write_text(
            "---\nname: code-review\nversion: 1.0.0\n---\nReview checklist.\n",
            encoding="utf-8",
        )

        scan = scan_personal_workspace(allowed_roots=[self.allowed_root], default_account="alice@example.com")
        self.assertEqual(scan.coverage.total_discovered, 4)
        self.assertEqual(scan.coverage.migratable_count, 3)
        self.assertEqual(scan.coverage.unmigratable_count, 1)

        # Step C: Test mid-flight failure rollback via strict public-ports-only proxy!
        failing_proxy = _PublicPortsOnlyGatewayProxy(gw, fail_on_nth_apply=2)
        mgr = PersonalMigrationManager(gateway=failing_proxy)
        plan_fail = plan_migration(self.alice, scan, gateway=failing_proxy, idempotency_key="idem-fail-test")
        failed_receipt = apply_migration(
            failing_proxy,
            self.alice,
            plan_fail,
            install_approved=True,
            rollback_on_failure=True,
            manager=mgr,
        )
        self.assertFalse(failed_receipt.ok)
        self.assertTrue(failed_receipt.rolled_back)
        self.assertIsNotNone(failed_receipt.rollback_receipt)
        # Newly created first plugin was rolled back, and `mcp.preexisting` is 100% untouched!
        all_after_fail = {p["plugin_id"] for p in gw.get_status(self.alice)["plugins"]}
        self.assertEqual(all_after_fail, {"mcp.preexisting"})
        self.assertEqual(gw.get_status(self.alice, plugin_id="mcp.preexisting")["plugin"]["generation"], pre_gen_before)

        # Step D: Now retry cleanly on the SAME gateway & manager (verifying post-rollback ABA-safe re-import!)
        clean_proxy = _PublicPortsOnlyGatewayProxy(gw)
        plan_ok = plan_migration(self.alice, scan, gateway=clean_proxy, idempotency_key="idem-ok-001")
        self.assertTrue(plan_ok.can_apply)
        self.assertEqual(len(plan_ok.reauth_groups), 1)  # `docs_http` had Authorization secret scrubbed!

        receipt_1 = apply_migration(
            clean_proxy,
            self.alice,
            plan_ok,
            idempotency_key="idem-ok-001",
            install_approved=True,
            grant_approved=True,
            enable_approved=True,
            run_probe=True,
            manager=mgr,
        )
        self.assertTrue(receipt_1.ok, f"Unexpected apply error: {receipt_1.error}")
        self.assertFalse(receipt_1.idempotent_replay)
        self.assertEqual(len(receipt_1.created_plugin_ids), 3)
        self.assertIn("mcp.preexisting", receipt_1.pre_existing_plugin_ids)
        # Coverage denominator still retains the unmigratable gap!
        self.assertEqual(receipt_1.coverage.coverage_denominator, 4)
        self.assertEqual(receipt_1.coverage.unmigratable_count, 1)

        statuses_by_id = {it.name: it.status for it in receipt_1.items}
        # `workspace_stdio` (auth_requirement="none") was granted + enabled + probed -> `verified`!
        self.assertEqual(statuses_by_id["workspace_stdio"], "verified")
        # `docs_http` (auth_requirement="reauth_required") stays safely `configured` until user re-authenticates!
        self.assertEqual(statuses_by_id["docs_http"], "configured")
        self.assertEqual(len(receipt_1.reauth_groups), 1)
        self.assertEqual(statuses_by_id["code-review"], "configured")
        self.assertEqual(statuses_by_id["closed-vision-hook"], "unmigratable")

        # Verify `mcp.preexisting` AND newly migrated `workspace_stdio` are LIVE and CALLABLE through W01 `PluginChatToolBridge`!
        callable_after = bridge.list_callable_tools(self.alice)
        stdio_item_id = next(it.item_id for it in scan.items if it.name == "workspace_stdio")
        stdio_migrated_pid = next(
            a.target_plugin_id for a in receipt_1.applied_items if a.item_id == stdio_item_id
        )
        callable_plugin_ids = {t["plugin_id"] for t in callable_after["tools"]}
        self.assertEqual(callable_plugin_ids, {"mcp.preexisting", stdio_migrated_pid})
        ping_tool = next(t for t in callable_after["tools"] if t["plugin_id"] == stdio_migrated_pid)
        inv_res = bridge.dispatch_chat_tool(
            self.alice,
            tool_key=ping_tool["tool_key"],
            arguments={"msg": "hello-from-w02"},
        )
        self.assertIn("migrated-stdio:hello-from-w02", json.dumps(inv_res))

        # Step E: Repeated `apply_migration` with same `idempotency_key` AND re-planned identical selection -> strictly idempotent!
        calls_before_replay = len(clean_proxy.calls)
        receipt_replay = apply_migration(
            clean_proxy,
            self.alice,
            plan_ok,
            idempotency_key="idem-ok-001",
            install_approved=True,
            manager=mgr,
        )
        self.assertTrue(receipt_replay.idempotent_replay)
        self.assertEqual(receipt_replay.migration_id, receipt_1.migration_id)
        self.assertEqual(len(clean_proxy.calls), calls_before_replay, "Idempotent replay makes zero extra gateway calls")

        # Re-planning against the gateway after apply detects `noop_existing` for all 3 items!
        replan = plan_migration(
            self.alice,
            scan,
            gateway=clean_proxy,
            known_plugin_origins=mgr.get_plugin_origins(self.alice),
            idempotency_key="idem-ok-002",
        )
        self.assertTrue(all(op.action == "noop_existing" for op in replan.operations))

        # Verify ZERO SQLite files created anywhere in `state_root` or `tmp_dir`!
        self._assert_zero_sqlite_files(self.tmp_dir)

        # Step F: Explicit `rollback_migration` removes ONLY newly created bindings and leaves `mcp.preexisting` intact & callable!
        rb = rollback_migration(clean_proxy, self.alice, receipt_1.migration_id, manager=mgr)
        self.assertEqual(set(rb.removed_plugin_ids), set(receipt_1.created_plugin_ids))
        self.assertEqual(rb.preserved_pre_existing_ids, ("mcp.preexisting",))

        remaining_plugins = {p["plugin_id"] for p in gw.get_status(self.alice)["plugins"]}
        self.assertEqual(remaining_plugins, {"mcp.preexisting"})
        self.assertEqual(gw.get_status(self.alice, plugin_id="mcp.preexisting")["plugin"]["generation"], pre_gen_before)

        # Pre-existing connection still dispatches cleanly after rollback!
        still_callable = bridge.dispatch_chat_tool(
            self.alice,
            tool_key=pre_tool_key,
            arguments={"msg": "still-alive"},
        )
        self.assertIn("preexisting-live:still-alive", json.dumps(still_callable))

    # ------------------------------------------------------------------
    # 4. Single-Owner Routine Handoff (`routine_handoff.py`)
    # ------------------------------------------------------------------

    def test_04_single_owner_routine_handoff_and_unknown_effect_fencing(self) -> None:
        with self.assertRaises(PersonalMigrationError) as dup_ctx:
            assert_single_scheduler_owner(True, True)
        self.assertEqual(dup_ctx.exception.code, "E_DUPLICATE_SCHEDULER_OWNER")

        (self.allowed_root / "routines.json").write_text(
            json.dumps({
                "routines": [
                    {
                        "job_id": "daily-arxiv",
                        "name": "Daily ArXiv Digest",
                        "schedule": "0 8 * * *",
                        "timezone": "Asia/Hong_Kong",
                        "conditions": ["weekday_only"],
                        "deadline": "2027-12-31T00:00:00Z",
                        "enabled": True,
                        "last_receipt": {
                            "run_id": "run-77",
                            "status": "succeeded",
                            "terminal_at": "2026-11-26T08:00:05Z",
                            "receipt_ref": "rcpt:arxiv:77",
                        },
                    },
                    {
                        "job_id": "inflight-sync",
                        "name": "In-Flight Mail Sync",
                        "schedule": "*/15 * * * *",
                        "timezone": "UTC",
                        "enabled": False,
                        "last_receipt": {
                            "run_id": "run-88",
                            "status": "unknown",
                            "terminal_at": None,
                            "receipt_ref": "rcpt:mail:88",
                        },
                    },
                    {
                        "job_id": "expired-reminder",
                        "name": "Expired Campaign Check",
                        "schedule": "0 9 * * *",
                        "timezone": "UTC",
                        "enabled": False,
                        "deadline": "2020-01-01T00:00:00Z",
                    },
                ]
            }),
            encoding="utf-8",
        )

        scan = scan_personal_workspace(allowed_roots=[self.allowed_root])
        by_name = {it.name: it for it in scan.items}

        # 1. Active source scheduler -> stages with `target_scheduler_enabled=False`, `active_owner="source"`
        arxiv_rec = build_routine_handoff(by_name["Daily ArXiv Digest"], now_iso="2026-11-27T04:00:00Z")
        self.assertTrue(arxiv_rec.source_scheduler_active)
        self.assertFalse(arxiv_rec.target_scheduler_enabled)
        self.assertEqual(arxiv_rec.active_owner, "source")
        self.assertEqual(arxiv_rec.schedule, "0 8 * * *")
        self.assertEqual(arxiv_rec.timezone, "Asia/Hong_Kong")
        self.assertEqual(arxiv_rec.deadline, "2027-12-31T00:00:00Z")
        self.assertEqual(arxiv_rec.last_receipt["receipt_ref"], "rcpt:arxiv:77")

        # Attempting to enable Mimi scheduler before quiescing source host MUST fail closed!
        with self.assertRaises(PersonalMigrationError) as err_dup:
            transition_routine_owner(arxiv_rec, target_enabled=True, source_quiesced_confirmed=False)
        self.assertEqual(err_dup.exception.code, "E_DUPLICATE_SCHEDULER_OWNER")

        # Once source host is explicitly confirmed quiesced -> transfers single ownership cleanly!
        handed_over = transition_routine_owner(
            arxiv_rec,
            target_enabled=True,
            source_quiesced_confirmed=True,
            now_iso="2026-11-27T04:05:00Z",
        )
        self.assertFalse(handed_over.source_scheduler_active)
        self.assertTrue(handed_over.target_scheduler_enabled)
        self.assertEqual(handed_over.active_owner, "target_mimi")

        # 2. Unknown in-flight effect -> blocks automatic activation until reconciled!
        unknown_rec = build_routine_handoff(by_name["In-Flight Mail Sync"], now_iso="2026-11-27T04:00:00Z")
        self.assertTrue(unknown_rec.has_unknown_effect)
        self.assertTrue(unknown_rec.reconcile_required)
        with self.assertRaises(PersonalMigrationError) as err_unk:
            transition_routine_owner(unknown_rec, target_enabled=True, source_quiesced_confirmed=True)
        self.assertEqual(err_unk.exception.code, "E_UNKNOWN_SIDE_EFFECT")

        reconciled = transition_routine_owner(
            unknown_rec,
            target_enabled=True,
            source_quiesced_confirmed=True,
            reconciled_receipt={"run_id": "run-88", "status": "succeeded", "receipt_ref": "rcpt:mail:88"},
            now_iso="2026-11-27T04:10:00Z",
        )
        self.assertTrue(reconciled.target_scheduler_enabled)
        self.assertFalse(reconciled.has_unknown_effect)

        # 3. Expired deadline -> never extended or enabled!
        exp_rec = build_routine_handoff(by_name["Expired Campaign Check"], now_iso="2026-11-27T04:00:00Z")
        self.assertEqual(exp_rec.handoff_state, "expired_deadline")
        with self.assertRaises(PersonalMigrationError) as err_dl:
            transition_routine_owner(exp_rec, target_enabled=True, source_quiesced_confirmed=True, now_iso="2026-11-27T04:00:00Z")
        self.assertEqual(err_dl.exception.code, "E_DEADLINE")

    # ------------------------------------------------------------------
    # 5. Server HTTP Feature Routes (`/api/features/migration/{scan,plan,apply,rollback,status}`)
    # ------------------------------------------------------------------

    def test_05_server_feature_routes_fail_closed_auth_and_e2e_lifecycle(self) -> None:
        gw = self._new_gateway()
        app = App()
        app.services["plugin_gateway"] = gw
        app.services["migration_allowed_roots"] = [str(self.allowed_root)]
        register_migration_feature(app)

        (self.allowed_root / "AGENTS.md").write_text("# Team Rules\nUse strict types.\n", encoding="utf-8")

        def _call(method: str, path: str, *, auth=None, json_body=None, query=None):
            matched_handler = None
            params = {}
            for m, _, pat, h in app.routes:
                if m == method:
                    match = pat.match(path)
                    if match:
                        matched_handler = h
                        params = match.groupdict()
                        break
            self.assertIsNotNone(matched_handler, f"Route not registered: {method} {path}")
            req = Request(
                method=method,
                path=path,
                query=query or {},
                headers={},
                body=b"",
                json=json_body,
                auth=auth,
                params=params,
            )
            return matched_handler(req)

        # 1. Fail-closed `401 AUTHENTICATION_REQUIRED` across all 5 routes
        for method, route in (
            ("POST", "/api/features/migration/scan"),
            ("POST", "/api/features/migration/plan"),
            ("POST", "/api/features/migration/apply"),
            ("POST", "/api/features/migration/rollback"),
            ("GET", "/api/features/migration/status"),
        ):
            with self.assertRaises(ApiError) as auth_err:
                _call(method, route, auth=None, json_body={})
            self.assertEqual(auth_err.exception.status, 401)
            self.assertEqual(auth_err.exception.code, "AUTHENTICATION_REQUIRED")

        # 2. Requesting a root outside `app.services["migration_allowed_roots"]` fails closed with 403!
        with self.assertRaises(ApiError) as esc_err:
            _call(
                "POST",
                "/api/features/migration/scan",
                auth=self.alice,
                json_body={"allowed_roots": [str(self.outside_root)]},
            )
        self.assertEqual(esc_err.exception.status, 403)
        self.assertEqual(esc_err.exception.code, "E_SYMLINK_ESCAPE")

        # 3. Valid scan -> plan -> unapproved apply denied (403) -> approved apply -> status -> cross-user denied -> rollback
        scan_res = _call("POST", "/api/features/migration/scan", auth=self.alice, json_body={})
        self.assertEqual(scan_res["contract_version"], MIGRATION_CONTRACT_VERSION)
        self.assertEqual(len(scan_res["items"]), 1)

        plan_res = _call(
            "POST",
            "/api/features/migration/plan",
            auth=self.alice,
            json_body={"scan_id": scan_res["scan_id"]},
        )
        self.assertTrue(plan_res["can_apply"])

        # Missing `install_approved: true` -> 403 E_GRANT_DENIED
        with self.assertRaises(ApiError) as deny_err:
            _call(
                "POST",
                "/api/features/migration/apply",
                auth=self.alice,
                json_body={"plan_id": plan_res["plan_id"], "install_approved": False},
            )
        self.assertEqual(deny_err.exception.status, 403)

        apply_res = _call(
            "POST",
            "/api/features/migration/apply",
            auth=self.alice,
            json_body={"plan_id": plan_res["plan_id"], "install_approved": True},
        )
        self.assertTrue(apply_res["ok"])
        mig_id = apply_res["migration_id"]

        # Bob cannot access or roll back Alice's migration receipt!
        with self.assertRaises(ApiError) as bob_err:
            _call(
                "POST",
                "/api/features/migration/rollback",
                auth=self.bob,
                json_body={"migration_id": mig_id},
            )
        self.assertIn(bob_err.exception.status, (403, 404))

        status_res = _call(
            "GET",
            "/api/features/migration/status",
            auth=self.alice,
            query={"migration_id": mig_id},
        )
        self.assertEqual(status_res["migration"]["migration_id"], mig_id)
        self.assertEqual(len(status_res["gateway_plugins"]), 1)

        rb_res = _call(
            "POST",
            "/api/features/migration/rollback",
            auth=self.alice,
            json_body={"migration_id": mig_id},
        )
        self.assertTrue(rb_res["ok"])
        self.assertEqual(len(rb_res["removed_plugin_ids"]), 1)

        after_status = _call("GET", "/api/features/migration/status", auth=self.alice)
        self.assertEqual(after_status["gateway_plugins"], [])

    def test_06_restart_durability_restores_receipts_idempotency_routines_and_rollback(self) -> None:
        """A08: New gateway + manager instances after host restart restore receipts, dedup index, and routines."""
        script_path = self.tmp_dir / "restart_mcp.py"
        script_path.write_text(STDIO_MCP_SCRIPT, encoding="utf-8")
        restart_cfg = self.allowed_root / "restart_client.json"
        restart_cfg.write_text(
            json.dumps(
                {
                    "source_client": "claude",
                    "mcpServers": {
                        "restart-echo": {
                            "command": sys.executable,
                            "args": [str(script_path)],
                        }
                    },
                    "routines": [
                        {
                            "routine_id": "rt-daily-brief",
                            "name": "Daily brief",
                            "schedule": "0 8 * * *",
                            "timezone": "Asia/Hong_Kong",
                            "conditions": ["inbox_nonempty"],
                            "deadline": "2027-12-31T23:59:59Z",
                            "last_receipt": {"status": "completed", "run_id": "orig-run-1"},
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        scan = scan_personal_workspace(
            allowed_roots=[self.allowed_root],
            client_specs=[{"path": str(restart_cfg), "source_client": "claude", "scope": "user", "account": "alice@example.com"}],
        )
        plan = plan_migration(self.alice, scan)
        self.assertTrue(plan.can_apply)

        gw1 = self._new_gateway()
        mgr1 = PersonalMigrationManager(gateway=gw1)
        receipt1 = apply_migration(
            gw1,
            self.alice,
            plan,
            install_approved=True,
            idempotency_key="idem-restart-a08-1",
            manager=mgr1,
        )
        self.assertTrue(receipt1.ok)
        self.assertFalse(receipt1.idempotent_replay)
        self.assertEqual(len(receipt1.routine_handoffs), 1)

        # Simulate host process restart: brand-new UnifiedPluginGateway + fresh PersonalMigrationManager
        gw2 = self._new_gateway()
        mgr2 = PersonalMigrationManager(gateway=gw2)

        restored_receipt = mgr2.get_receipt(self.alice, receipt1.migration_id)
        self.assertEqual(restored_receipt.migration_id, receipt1.migration_id)
        self.assertEqual(restored_receipt.created_plugin_ids, receipt1.created_plugin_ids)
        with self.assertRaises(PersonalMigrationError) as bob_err:
            mgr2.get_receipt(self.bob, receipt1.migration_id)
        self.assertEqual(bob_err.exception.code, "E_GRANT_DENIED")

        restored_routines = mgr2.get_existing_routines(self.alice)
        self.assertEqual(len(restored_routines), 1)
        rt_key, rt_doc = next(iter(restored_routines.items()))
        self.assertIn("daily-brief", rt_key)
        self.assertEqual(rt_doc["active_owner"], "source")
        self.assertFalse(rt_doc["target_scheduler_enabled"])
        self.assertEqual(rt_doc["conditions"], ["inbox_nonempty"])
        self.assertEqual(rt_doc["last_receipt"]["run_id"], "orig-run-1")
        self.assertEqual(rt_doc["deadline"], "2027-12-31T23:59:59Z")

        # Deduplication survives restart across both idempotency_key and plan_digest!
        replay_by_key = apply_migration(
            gw2,
            self.alice,
            plan,
            install_approved=True,
            idempotency_key="idem-restart-a08-1",
            manager=mgr2,
        )
        self.assertTrue(replay_by_key.idempotent_replay)
        self.assertEqual(replay_by_key.migration_id, receipt1.migration_id)

        replay_by_digest = apply_migration(
            gw2,
            self.alice,
            plan,
            install_approved=True,
            idempotency_key="idem-restart-a08-new-key",
            manager=mgr2,
        )
        self.assertTrue(replay_by_digest.idempotent_replay)
        self.assertEqual(replay_by_digest.migration_id, receipt1.migration_id)

        # Rollback persists across a subsequent restart too
        rb = rollback_migration(gw2, self.alice, receipt1.migration_id, manager=mgr2)
        self.assertEqual(rb.removed_plugin_ids, receipt1.created_plugin_ids)

        gw3 = self._new_gateway()
        mgr3 = PersonalMigrationManager(gateway=gw3)
        after_rb = mgr3.get_receipt(self.alice, receipt1.migration_id)
        self.assertTrue(after_rb.rolled_back)
        self.assertEqual(mgr3.get_existing_routines(self.alice), {})

        # Verify atomic 0600 JSON file without second SQLite DB or raw secrets
        state_file = self.state_root / "plugins" / "personal_migration_state.json"
        self.assertTrue(state_file.is_file())
        self.assertEqual(os.stat(state_file).st_mode & 0o777, 0o600)
        self.assertFalse(has_raw_secret(state_file.read_text(encoding="utf-8")))
        db_files = [
            p for p in (self.state_root / "plugins").rglob("*")
            if p.suffix.lower() in (".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")
        ]
        self.assertEqual(db_files, [])


if __name__ == "__main__":
    unittest.main()
