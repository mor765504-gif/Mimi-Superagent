"""VNext18 Import and Migration comprehensive acceptance tests (5 separate receipts).

Verifies:
1. Receipt 1 (Source Import): Hermes Agent Importers (openclaw, claude-code, codex, cursor, grok-bot +
   incremental sync), LibreChat-derived ChatGPT & Claude parsers, Google Takeout Gemini (JSON & HTML),
   and Quick Memory Import (text extraction + 4-layer classification), with zero raw secrets.
2. Receipt 2 (Deduplication): Idempotent replay & cross-destination deduplication across Chat History,
   Library, 4-Layer Memory, and Capability Center.
3. Receipt 3 (Rollback): Safe rollback removes ONLY newly created items across all 4 destinations while
   preserving pre-existing plugins, sessions, attachments, and memories.
4. Receipt 4 (4-Layer Memory Retrieval & 4-Way Routing): Real single-DB Core `MemoryBackend` +
   `target_role` + `attachments` + `UnifiedPluginGateway` routing and 4-layer memory retrieval.
5. Receipt 5 (Library Attachment + DSH Preview Ref): Canonical `mimi-resource://file/...` &
   `mimi-resource://artifact/...` refs (`ui-sidebar-documentpreview`) end-to-end through UI26 App HTTP routes.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_DIR = REPO_ROOT / "frontend"
for p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from adapters.personal_migration import (
    HERMES_IMPORTER_SOURCES,
    PersonalMigrationError,
    PersonalMigrationManager,
    apply_migration,
    assert_zero_secrets,
    compute_coverage_summary,
    compute_source_digest,
    conversations_to_migration_items,
    detect_and_parse_conversation_export,
    parse_quick_memory_text,
    plan_migration,
    rollback_migration,
    scan_hermes_agent_source,
)
from adapters.personal_migration.models import ScanReport, canonical_json_sha256, utc_now_iso
from adapters.plugin_gateway import UnifiedPluginGateway
from assisthub_core.memory_service import MemoryService, bind_host_memory
from assisthub_core.store import Store
from deploy.mimi_cli.mimi_onboarding import FirstRunFlow
from frontend.server.app import App, Request
from frontend.server.features.attachments.feature import list_library_attachments
from frontend.server.features.mimi_memory.feature import MemoryBackend
from frontend.server.features.personal_migration.feature import register as register_migration_feature
from frontend.server.features.target_role.feature import list_imported_chat_history
from frontend.server.shared.transport import ApiError


class _InMemoryCoreMemoryClient:
    """Deterministic in-memory Core memory protocol adapter implementing get_memory_snapshot/upsert_context/withdraw_context."""

    def __init__(self, owner_ref: str, scope: str, initial_facts: list[dict] | None = None) -> None:
        self.owner_ref = owner_ref
        self.scope = scope
        self.scope_revision = 1
        self.facts: list[dict] = list(initial_facts or [])
        self.tombstones: list[dict] = []
        self._seq = len(self.facts)

    def memory(self, operation: str, args: dict, *, selector: str) -> dict:
        if operation == "get_memory_snapshot":
            return {
                "owner_ref": self.owner_ref,
                "scope": self.scope,
                "scope_revision": str(self.scope_revision),
                "facts": [dict(f) for f in self.facts],
                "tombstones": list(self.tombstones),
            }
        if operation == "upsert_context":
            if str(args.get("expected_scope_revision")) != str(self.scope_revision):
                return {"applied": False, "reason": "version_conflict", "context": None}
            skey = args["subject_key"]
            existing = next((f for f in self.facts if f["subject_key"] == skey), None)
            if existing is not None:
                return {"applied": True, "reason": "already_recorded", "context": dict(existing)}
            self._seq += 1
            self.scope_revision += 1
            ctx_obj = {
                "owner_ref": self.owner_ref,
                "scope": self.scope,
                "context_id": f"ctx-{self._seq:04d}",
                "subject_key": skey,
                "summary": args["summary"],
                "version": 1,
                "updated_at": "2026-12-01T04:00:00Z",
            }
            self.facts.append(ctx_obj)
            return {"applied": True, "reason": "recorded", "context": dict(ctx_obj)}
        if operation == "withdraw_context":
            if str(args.get("expected_scope_revision")) != str(self.scope_revision):
                return {"applied": False, "reason": "version_conflict", "context": None}
            skey = args["subject_key"]
            idx = next((i for i, f in enumerate(self.facts) if f["subject_key"] == skey), None)
            if idx is None:
                return {"applied": False, "reason": "not_found", "context": None}
            removed = self.facts.pop(idx)
            self.scope_revision += 1
            self.tombstones.append({"subject_key": skey, "version": removed["version"]})
            return {"applied": True, "reason": "withdrawn", "context": dict(removed)}
        raise ValueError(f"Unsupported operation: {operation}")


class TestV18ImportAndMigration(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="v18-mig-")).resolve()
        self.roots_dir = self.tmp_dir / "sources"
        self.state_root = self.tmp_dir / "state"
        self.roots_dir.mkdir(parents=True)
        self.state_root.mkdir(parents=True)
        self.identity = {
            "authenticated": True,
            "principal": "alice",
            "profile": "default",
            "account": "alice@example.com",
            "task_scope": "migration",
            "generation": 1,
        }

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _assert_no_second_sqlite(self) -> None:
        for dp, _, fns in os.walk(self.tmp_dir):
            for fn in fns:
                self.assertFalse(
                    fn.lower().endswith((".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")),
                    f"Forbidden SQLite DB created at {dp}/{fn}",
                )

    def _write_upstream_fixtures(self) -> dict[str, Path]:
        # 1. OpenClaw
        oc = self.roots_dir / ".openclaw"
        (oc / "skills" / "paper-brief").mkdir(parents=True)
        (oc / "SOUL.md").write_text("# Identity\n- Role: Research assistant focused on citations.\n", encoding="utf-8")
        (oc / "USER.md").write_text("- My name is Alice and my time zone is Asia/Shanghai.\n", encoding="utf-8")
        (oc / "MEMORY.md").write_text("# Rules\n- Always verify primary sources before citing.\n", encoding="utf-8")
        (oc / "openclaw.json").write_text(json.dumps({
            "default_model": "gpt-4o",
            "api_key": "sk-openclaw-raw-secret-1234567890",
            "mcpServers": {
                "notes": {"url": "https://mcp.notes.example/mcp", "headers": {"Authorization": "Bearer sk-raw-header-1234567890"}},
            },
        }), encoding="utf-8")
        (oc / "skills" / "paper-brief" / "SKILL.md").write_text("---\nname: paper-brief\n---\nSummarize papers.", encoding="utf-8")

        # 2. Claude Code (+ sibling .claude.json)
        cc = self.roots_dir / ".claude"
        (cc / "skills" / "code-audit").mkdir(parents=True)
        (cc / "commands").mkdir(parents=True)
        (cc / "CLAUDE.md").write_text("# Repo Rules\n- Never skip type checks.\n", encoding="utf-8")
        (cc / "settings.json").write_text(json.dumps({
            "permissions": {"allow": ["Bash(npm run test:*)"], "deny": ["Bash(rm -rf:*)"]},
        }), encoding="utf-8")
        (self.roots_dir / ".claude.json").write_text(json.dumps({
            "mcpServers": {"github": {"command": "npx", "args": ["-y", "server-github"], "env": {"GITHUB_TOKEN": "ghp_secret1234567890abcdef"}}},
        }), encoding="utf-8")
        (cc / "skills" / "code-audit" / "SKILL.md").write_text("---\nname: code-audit\n---\nAudit diffs.", encoding="utf-8")
        (cc / "commands" / "ship.md").write_text("Slash command", encoding="utf-8")

        # 3. Codex CLI
        cx = self.roots_dir / ".codex"
        (cx / "memories").mkdir(parents=True)
        (cx / "skills" / "sql-helper").mkdir(parents=True)
        (cx / "AGENTS.md").write_text("- Workflow: step 1 check schema, step 2 run pytest.\n", encoding="utf-8")
        (cx / "memories" / "project.md").write_text("- Observed slow query on orders table in session.\n", encoding="utf-8")
        (cx / "config.toml").write_text('[mcp_servers.docs]\nurl = "https://docs.example/mcp"\n', encoding="utf-8")
        (cx / "skills" / "sql-helper" / "SKILL.md").write_text("---\nname: sql-helper\n---\nInspect SQL.", encoding="utf-8")

        # 4. Cursor (.cursor/rules/*.mdc with YAML frontmatter + nested skills)
        cu = self.roots_dir / ".cursor"
        (cu / "rules").mkdir(parents=True)
        (cu / "skills" / "shipping" / "land-it").mkdir(parents=True)
        (cu / "rules" / "style.mdc").write_text("---\ndescription: TS rules\nalwaysApply: true\n---\n- Prefer strict TypeScript types.\n", encoding="utf-8")
        (cu / "mcp.json").write_text(json.dumps({"mcpServers": {"linear": {"url": "https://mcp.linear.example/mcp"}}}), encoding="utf-8")
        (cu / "skills" / "shipping" / "land-it" / "SKILL.md").write_text("---\nname: land-it\n---\nLand PRs.", encoding="utf-8")

        # 5. Grok Bot export (with fenced JSON + trailing comma + secret token to redact)
        gb = self.roots_dir / "grok"
        gb.mkdir(parents=True)
        (gb / "grok-bot-export-researcher.json").write_text(
            '```json\n'
            '{\n'
            '  "format": "grok-bot-export",\n'
            '  "version": 1,\n'
            '  "bots": [{\n'
            '    "name": "Research Twin",\n'
            '    "instructions": "Always cite primary docs.",\n'
            '    "memories": ["Tracks AI safety papers", "Token sk-live-secret1234567890abcdef"],\n'
            '    "user_facts": ["User prefers concise bullet summaries"],\n'
            '    "skills": [{"name": "digest", "instructions": "Produce 3-bullet digest"}],\n'
            '    "routines": [{"name": "morning-scan", "trigger": "schedule", "schedule_cron": "0 8 * * 1-5", "timezone": "UTC", "instruction": "Scan feeds"}],\n'
            '    "apps": [{"name": "arxiv-mcp", "mcp_url": "https://arxiv.example/mcp"}],\n'
            '  }]\n'
            '}\n'
            '```',
            encoding="utf-8",
        )
        return {"openclaw": oc, "claude-code": cc, "codex": cx, "cursor": cu, "grok-bot": gb}

    def test_receipt_1_all_upstream_sources_and_incremental_sync(self) -> None:
        """Receipt 1: Per-source fixture coverage across Hermes (5 agents + sync), LibreChat (ChatGPT/Claude), Gemini Takeout, Quick Memory."""
        fixtures = self._write_upstream_fixtures()

        # Verify all 5 Hermes Agent Importers
        for agent in HERMES_IMPORTER_SOURCES:
            items, digest = scan_hermes_agent_source(
                agent,
                fixtures[agent],
                allowed_roots=[self.roots_dir],
                account="alice@example.com",
            )
            self.assertGreaterEqual(len(items), 1, f"Expected items for {agent}")
            self.assertTrue(digest.startswith("sha256:"))
            assert_zero_secrets([it.to_dict() for it in items], f"$.hermes[{agent}]")

        # Verify Cursor frontmatter stripping and Claude Code slash command honesty
        cu_items, _ = scan_hermes_agent_source("cursor", fixtures["cursor"], allowed_roots=[self.roots_dir])
        rule_item = next(it for it in cu_items if it.name == "cursor-rules")
        joined_rules = " ".join(e["summary"] for e in rule_item.sanitized_config["memory_entries"])
        self.assertIn("Prefer strict TypeScript types", joined_rules)
        self.assertNotIn("alwaysApply", joined_rules)

        cc_items, _ = scan_hermes_agent_source("claude-code", fixtures["claude-code"], allowed_roots=[self.roots_dir])
        self.assertTrue(any(it.status == "unmigratable" and it.name == "claude-slash-commands" for it in cc_items))

        # Verify Hermes incremental sync digest skips unchanged & detects edits (ignoring credential files)
        d1 = compute_source_digest("codex", fixtures["codex"], [self.roots_dir])
        (fixtures["codex"] / "auth.json").write_text('{"token": "sk-ignored-credential-123456789"}', encoding="utf-8")
        d2 = compute_source_digest("codex", fixtures["codex"], [self.roots_dir])
        self.assertEqual(d1, d2, "Credential files must never change sync digest")
        (fixtures["codex"] / "AGENTS.md").write_text("- Updated instruction for sync.\n", encoding="utf-8")
        d3 = compute_source_digest("codex", fixtures["codex"], [self.roots_dir])
        self.assertNotEqual(d1, d3, "Content edit must change sync digest")

        # Verify LibreChat-derived ChatGPT export parser (mapping tree + thoughts + citation + attachment)
        chatgpt_export = [{
            "title": "Architecture Review",
            "create_time": 1730000000,
            "current_node": "n4",
            "mapping": {
                "n1": {"parent": None, "message": {"author": {"role": "system"}, "content": {"content_type": "text", "parts": ["sys"]}}},
                "n2": {"parent": "n1", "message": {"author": {"role": "user"}, "create_time": 1730000010, "content": {"content_type": "text", "parts": ["Review design.pdf"]}, "metadata": {"attachments": [{"id": "file-1", "name": "design.pdf", "mimeType": "application/pdf", "size": 2048}]}}},
                "n3": {"parent": "n2", "message": {"author": {"role": "assistant"}, "content": {"content_type": "thoughts", "thoughts": [{"content": "Checking constraints"}]}}},
                "n4": {"parent": "n3", "message": {"author": {"role": "assistant"}, "create_time": 1730000020, "content": {"content_type": "text", "parts": ["Looks solid cite0"]}, "metadata": {"model_slug": "gpt-4o", "citations": [{"start_ix": 12, "end_ix": 17, "metadata": {"title": "Spec", "url": "https://example.com/spec"}}]}}},
            },
        }]
        cg_convs = detect_and_parse_conversation_export(chatgpt_export)
        self.assertEqual(len(cg_convs), 1)
        self.assertEqual(cg_convs[0]["source_client"], "chatgpt")
        self.assertEqual(len(cg_convs[0]["messages"]), 2)
        self.assertEqual(cg_convs[0]["messages"][1]["thinking"], "Checking constraints")
        self.assertIn("[Spec](https://example.com/spec)", cg_convs[0]["messages"][1]["text"])
        self.assertEqual(cg_convs[0]["attachments"][0]["name"], "design.pdf")

        # Verify LibreChat-derived Claude export parser
        claude_export = [{
            "uuid": "claude-conv-1",
            "name": "Q4 Plan",
            "created_at": "2026-11-20T10:00:00Z",
            "chat_messages": [
                {"uuid": "m1", "sender": "human", "text": "Summarize notes", "attachments": [{"file_name": "q4.md", "file_type": "text/markdown", "file_size": 512, "extracted_content": "Key milestone Q4"}]},
                {"uuid": "m2", "sender": "assistant", "content": [{"type": "thinking", "thinking": "Drafting"}, {"type": "text", "text": "Here is the Q4 summary."}]},
            ],
        }]
        cl_convs = detect_and_parse_conversation_export(claude_export)
        self.assertEqual(cl_convs[0]["source_client"], "claude")
        self.assertEqual(cl_convs[0]["messages"][1]["thinking"], "Drafting")
        self.assertEqual(cl_convs[0]["attachments"][0]["name"], "q4.md")

        # Verify Google Takeout Gemini parser (JSON & HTML)
        gem_json = [{
            "header": "Gemini Apps",
            "title": "Prompted Explain 4-layer memory",
            "time": "2026-11-28T09:00:00Z",
            "subtitles": [{"name": "Layer A is Source, Layer B is Reading..."}],
            "attachedFiles": [{"name": "diagram.png", "mimeType": "image/png", "sizeBytes": 4096}],
        }]
        gem_convs = detect_and_parse_conversation_export(gem_json)
        self.assertEqual(gem_convs[0]["source_client"], "gemini")
        self.assertEqual(len(gem_convs[0]["messages"]), 2)
        self.assertEqual(gem_convs[0]["attachments"][0]["name"], "diagram.png")

        gem_html = "<div class='outer-cell'><div class='content-cell'>Prompted Hello Gemini<br>Hi Alice!</div></div>"
        gem_html_convs = detect_and_parse_conversation_export(gem_html, source_hint="gemini")
        self.assertEqual(gem_html_convs[0]["source_client"], "gemini")
        self.assertEqual(gem_html_convs[0]["messages"][0]["text"], "Hello Gemini")

        # Verify Quick Memory Import (extracts & classifies across 4 layers + scrubs secrets)
        qm_item = parse_quick_memory_text(
            "# User\n- My name is Alice and timezone is Asia/Shanghai.\n"
            "# Notes\n- Observed latency spike in session excerpt.\n"
            "# Rules\n- Always verify citations before delivery.\n"
            "# Workflow\n- Step 1 run tests then build artifact.\n"
            "- Secret sk-live-must-redact-1234567890abcdef\n"
        )
        assert_zero_secrets(qm_item.to_dict())
        layers = {e["layer"] for e in qm_item.sanitized_config["memory_entries"]}
        self.assertEqual(
            layers,
            {"layer_a_source", "layer_b_reading_record", "layer_c_derived_knowledge", "layer_d_published_skill"},
        )

    def test_receipts_2_to_5_routing_dedup_rollback_memory_and_dsh_via_http(self) -> None:
        """Receipts 2, 3, 4, 5: 4-way destination routing, deduplication, 4-layer memory retrieval, DSH preview refs, and rollback."""
        fixtures = self._write_upstream_fixtures()
        gw = UnifiedPluginGateway(self.state_root)
        self.addCleanup(gw.shutdown)

        # Seed a pre-existing plugin & pre-existing Core memory to verify rollback preserves them!
        pre_mem_client = _InMemoryCoreMemoryClient(
            owner_ref="owner-alice",
            scope="user:personal",
            initial_facts=[{
                "owner_ref": "owner-alice",
                "scope": "user:personal",
                "context_id": "ctx-0001",
                "subject_key": "preexisting:preference",
                "summary": "Pre-existing user preference kept intact",
                "version": 1,
                "updated_at": "2026-11-01T00:00:00Z",
            }],
        )
        mem_backend = MemoryBackend(
            pre_mem_client,
            [{
                "principal": "alice",
                "profile": "default",
                "owner_ref": "owner-alice",
                "scope": "user:personal",
                "selector": "sel-alice",
                "read": True,
                "write": True,
            }],
        )

        # Build UI26 App with real services (single DB / store, NO second DB)
        caller = dict(self.identity)
        app = App(
            FRONTEND_DIR,
            services={
                "plugin_gateway": gw,
                "mimi_memory": mem_backend,
                "migration_allowed_roots": {("alice", "default"): [self.roots_dir]},
                "migration_auth": lambda _req: dict(caller),
            },
        )
        register_migration_feature(app)

        def call(method: str, path: str, body: dict | None = None, query: dict | None = None):
            try:
                status, resp_body = app.handle(Request(
                    method=method,
                    path=path,
                    query=query or {},
                    headers={"Content-Type": "application/json"},
                    json=body,
                    body=json.dumps(body).encode("utf-8") if body is not None else b"",
                ))
            except ApiError as exc:
                return exc.status, {"error": exc.code}
            if isinstance(resp_body, dict):
                return status, resp_body
            return status, json.loads(resp_body.body.decode("utf-8"))

        # Seed a pre-existing ChatGPT/Cursor + Gemini + Codex combined ScanReport via HTTP endpoints
        st_scan, codex_scan = call("POST", "/api/features/migration/scan", {
            "source_type": "codex",
            "source_path": str(fixtures["codex"]),
            "allowed_roots": [str(self.roots_dir)],
        })
        self.assertEqual(st_scan, 200)
        self.assertGreaterEqual(len(codex_scan["items"]), 3)

        chatgpt_payload = [{
            "title": "Design Spec Chat",
            "create_time": 1730000000,
            "mapping": {
                "n1": {"parent": None, "message": {"author": {"role": "user"}, "create_time": 1730000010, "content": {"content_type": "text", "parts": ["Check spec.pdf"]}, "metadata": {"attachments": [{"id": "att-99", "name": "spec.pdf", "mimeType": "application/pdf", "size": 4096}]}}},
                "n2": {"parent": "n1", "message": {"author": {"role": "assistant"}, "create_time": 1730000020, "content": {"content_type": "text", "parts": ["Verified spec."]}}},
                "n3": {"parent": "n2", "message": {"author": {"role": "tool"}, "content": {"content_type": "text", "parts": ["Archived tool approval"]}}},
            },
        }]
        st_parse, chat_scan = call("POST", "/api/features/migration/parse-import", {
            "source_type": "chatgpt",
            "payload": chatgpt_payload,
        })
        self.assertEqual(st_parse, 200)

        # Combine codex (skills + mcp + 4-layer memories) + chatgpt (conversation + attachment) into one plan & apply
        combined_items = list(codex_scan["items"]) + list(chat_scan["items"])
        combined_report = {
            "contract_version": codex_scan["contract_version"],
            "scan_id": "scan-combined-v18",
            "scanned_at": utc_now_iso(),
            "host_label": "local-host",
            "allowed_roots": [str(self.roots_dir)],
            "items": combined_items,
            "blocked_paths": [],
        }

        st_plan, plan_doc = call("POST", "/api/features/migration/plan", {
            "scan_report": combined_report,
            "idempotency_key": "idem-v18-4way-001",
        })
        self.assertEqual(st_plan, 200)
        self.assertTrue(plan_doc["can_apply"])
        dest_counts = plan_doc["diff_summary"]["destination_counts"]
        self.assertGreaterEqual(dest_counts["chat_history"], 1)
        self.assertGreaterEqual(dest_counts["library"], 1)
        self.assertGreaterEqual(dest_counts["memory_management"], 1)
        self.assertGreaterEqual(dest_counts["capability_center"], 1)

        # Apply (4-Way Destination Routing!)
        st_apply, receipt = call("POST", "/api/features/migration/apply", {
            "plan": plan_doc,
            "idempotency_key": "idem-v18-4way-001",
            "install_approved": True,
        })
        self.assertEqual(st_apply, 200)
        self.assertTrue(receipt["ok"], msg=repr(receipt))
        self.assertFalse(receipt["idempotent_replay"])
        self.assertNotIn("Archived tool approval", json.dumps(receipt))

        routing = receipt["destination_routing"]
        self.assertEqual(len(routing["chat_history"]["created_session_ids"]), 1)
        self.assertEqual(len(routing["library"]["created_attachment_ids"]), 1)
        self.assertGreaterEqual(len(routing["memory_management"]["created_memory_keys"]), 2)
        self.assertGreaterEqual(len(routing["capability_center"]["created_plugin_ids"]), 2)

        # Receipt 5: Verify Library attachment + canonical DSH preview ref (`mimi-resource://`)
        dsh_refs = routing["library"]["dsh_preview_refs"]
        self.assertTrue(any(r.startswith("mimi-resource://file/") and r.endswith("/spec.pdf") for r in dsh_refs))
        lib_records = list_library_attachments(app.services, self.identity)
        self.assertEqual(len(lib_records), 1)
        self.assertEqual(lib_records[0]["preview_component"], "ui-sidebar-documentpreview")
        self.assertTrue(lib_records[0]["dsh_artifact_ref"].startswith("mimi-resource://artifact/"))

        # Verify Chat History landed in `target_role` projection
        chat_sessions = list_imported_chat_history(app.services, self.identity)
        self.assertEqual(len(chat_sessions), 1)
        self.assertEqual(chat_sessions[0]["title"], "Design Spec Chat")

        # Verify GET /api/features/migration/destinations projection
        st_dest, dest_res = call("GET", "/api/features/migration/destinations")
        self.assertEqual(st_dest, 200)
        self.assertEqual(len(dest_res["chat_history"]), 1)
        self.assertEqual(len(dest_res["library"]), 1)
        self.assertGreaterEqual(len(dest_res["memory_management"]), 2)
        self.assertGreaterEqual(len(dest_res["capability_center"]), 2)

        # Receipt 4: Verify 4-layer memory landed in single Core `mimi_memory` DB & is retrievable!
        snap = mem_backend.snapshot(self.identity, "user:personal")
        self.assertGreaterEqual(len(snap["facts"]), 3)  # 1 pre-existing + >=2 imported
        st_search, search_res = call("GET", "/api/features/migration/memories/search", query={"q": ["pytest"]})
        self.assertEqual(st_search, 200)
        self.assertGreaterEqual(search_res["count"], 1)
        st_layer, layer_res = call("GET", "/api/features/migration/memories/search", query={"layer": ["layer_b_reading_record"]})
        self.assertEqual(st_layer, 200)
        self.assertGreaterEqual(layer_res["count"], 1)

        # Receipt 2: Verify Idempotent Replay & Cross-Destination Deduplication
        st_replay, replay_receipt = call("POST", "/api/features/migration/apply", {
            "plan": plan_doc,
            "idempotency_key": "idem-v18-4way-001",
            "install_approved": True,
        })
        self.assertEqual(st_replay, 200)
        self.assertTrue(replay_receipt["idempotent_replay"])

        # Re-run a brand-new plan/apply with a DIFFERENT idempotency_key -> destinations MUST deduplicate!
        st_plan2, plan2 = call("POST", "/api/features/migration/plan", {
            "scan_report": combined_report,
            "idempotency_key": "idem-v18-4way-002",
        })
        self.assertEqual(st_plan2, 200)
        st_apply2, receipt2 = call("POST", "/api/features/migration/apply", {
            "plan": plan2,
            "idempotency_key": "idem-v18-4way-002",
            "install_approved": True,
        })
        self.assertEqual(st_apply2, 200)
        self.assertEqual(len(receipt2["destination_routing"]["chat_history"]["created_session_ids"]), 0)
        self.assertEqual(receipt2["destination_routing"]["chat_history"]["deduplicated"], 1)
        self.assertEqual(len(receipt2["destination_routing"]["library"]["created_attachment_ids"]), 0)
        self.assertEqual(receipt2["destination_routing"]["library"]["deduplicated"], 1)
        self.assertEqual(len(receipt2["destination_routing"]["memory_management"]["created_memory_keys"]), 0)
        self.assertGreaterEqual(receipt2["destination_routing"]["memory_management"]["deduplicated"], 2)

        # A scan, plan and migration receipt are bound to the host identity.
        caller["principal"] = "bob"
        self.assertEqual(call("POST", "/api/features/migration/scan", {
            "allowed_roots": [str(self.roots_dir)]
        })[0], 403)
        self.assertEqual(call("POST", "/api/features/migration/plan", {"scan_report": combined_report})[0], 404)
        self.assertEqual(call("POST", "/api/features/migration/apply", {
            "plan": plan_doc, "install_approved": True,
        })[0], 404)
        self.assertEqual(call("POST", "/api/features/migration/rollback", {"receipt": receipt})[0], 403)
        self.assertEqual(call("GET", "/api/features/migration/destinations")[1], {
            "chat_history": [], "library": [], "memory_management": [], "capability_center": [],
        })
        caller["principal"] = "alice"
        forged = {**plan_doc, "operations": []}
        self.assertEqual(call("POST", "/api/features/migration/apply", {
            "plan": forged, "install_approved": True,
        })[0], 409)
        self.assertEqual(call("POST", "/api/features/migration/rollback", {
            "receipt": {"migration_id": "made-up", "created_plugin_ids": receipt["created_plugin_ids"]},
        })[0], 404)

        # Receipt 3: An unconfirmed withdrawal stays retryable. The next undo removes only this migration's records.
        with patch.object(mem_backend, "mutate", return_value={"receipt": {"applied": None}}):
            failed_undo, _ = call("POST", "/api/features/migration/rollback", {"migration_id": receipt["migration_id"]})
        self.assertEqual(failed_undo, 409)
        status_after_failure = call("GET", "/api/features/migration/status", query={"migration_id": receipt["migration_id"]})[1]
        self.assertFalse(status_after_failure["migration"]["rolled_back"])

        st_rb, rb = call("POST", "/api/features/migration/rollback", {
            "migration_id": receipt["migration_id"],
        })
        self.assertEqual(st_rb, 200)
        self.assertTrue(rb["ok"])
        self.assertEqual(len(rb["removed_session_ids"]), 1)
        self.assertEqual(len(rb["removed_attachment_ids"]), 1)
        self.assertGreaterEqual(len(rb["removed_memory_keys"]), 2)
        self.assertGreaterEqual(len(rb["removed_plugin_ids"]), 2)

        # Verify pre-existing memory fact survived rollback intact!
        snap_after = mem_backend.snapshot(self.identity, "user:personal")
        self.assertEqual(len(snap_after["facts"]), 1)
        self.assertEqual(snap_after["facts"][0]["subject_key"], "preexisting:preference")
        self.assertEqual(len(list_imported_chat_history(app.services, self.identity)), 0)
        self.assertEqual(len(list_library_attachments(app.services, self.identity)), 0)

        # Verify ZERO second SQLite DB anywhere
        self._assert_no_second_sqlite()

    def test_real_core_memory_dedup_and_undo_preserve_existing_and_corrected_facts(self) -> None:
        store = Store(self.state_root / "core.db", self.state_root / "blobs")
        self.addCleanup(store.close)
        grant = {"scope": "user:personal", "owner_ref": "alice", "read": True, "write": True}
        core = MemoryService(
            store, {"alice-memory": grant}, lambda: datetime.now(timezone.utc),
            recovery_guard=bind_host_memory(store, provision=True),
        )

        class CorePort:
            def memory(self, operation, args, *, selector):
                return core.call(operation, args, selector)

        memory = MemoryBackend(CorePort(), [{
            **grant, "principal": "alice", "profile": "default", "selector": "alice-memory",
        }])
        existing = memory.mutate(self.identity, "remember", {
            "scope": grant["scope"], "subject_key": "existing", "summary": "Prefer existing defaults",
            "request_key": "seed-existing", "expected_scope_revision": "0", "expected_version": 0,
        })
        self.assertTrue(existing["receipt"]["applied"])

        item = parse_quick_memory_text("- Prefer existing defaults\n- Prefer tab indentation\n- Prefer dry runs")
        digest = canonical_json_sha256(item.to_dict())
        scan = ScanReport(
            scan_id="scan-core-memory", scanned_at=utc_now_iso(), host_label="local-host",
            allowed_roots=(), items=(item,), blocked_paths=(),
            coverage=compute_coverage_summary([item]), scan_digest=digest,
        )
        gw = UnifiedPluginGateway(self.state_root)
        self.addCleanup(gw.shutdown)
        mgr = PersonalMigrationManager(gateway=gw)
        plan = plan_migration(self.identity, scan)
        services = {"mimi_memory": memory}
        receipt = apply_migration(gw, self.identity, plan, manager=mgr, destination_services=services)
        self.assertTrue(receipt.ok, receipt.error)
        routing = receipt.destination_routing["memory_management"]
        self.assertEqual(routing["deduplicated"], 1)
        self.assertEqual(len(routing["created_memory_keys"]), 2)

        snapshot = memory.snapshot(self.identity, grant["scope"])
        fact = next(row for row in snapshot["facts"] if "tab indentation" in row["summary"])
        correction = memory.mutate(self.identity, "remember", {
            "scope": grant["scope"], "subject_key": fact["subject_key"], "summary": "Prefer space indentation",
            "request_key": "correct-indent", "expected_scope_revision": snapshot["scope_revision"],
            "expected_version": fact["version"],
        })
        self.assertTrue(correction["receipt"]["applied"])
        self.assertEqual(mgr.search_memories(self.identity, query="space indentation", mimi_memory=memory)["count"], 1)
        undo = rollback_migration(gw, self.identity, receipt.migration_id, manager=mgr, destination_services=services)
        self.assertFalse(undo.errors)
        self.assertEqual(len(undo.removed_memory_keys), 1)
        self.assertEqual(
            {row["summary"] for row in memory.snapshot(self.identity, grant["scope"])["facts"]},
            {"Prefer existing defaults", "Prefer space indentation"},
        )
        replay = apply_migration(gw, self.identity, plan, manager=mgr, destination_services=services)
        self.assertTrue(replay.ok, replay.error)
        self.assertNotEqual(replay.migration_id, receipt.migration_id)
        self.assertEqual(replay.destination_routing["memory_management"]["skipped_withdrawn"], 1)
        self.assertEqual(mgr.search_memories(self.identity, query="dry runs", mimi_memory=memory)["count"], 0)

    def test_authorized_takeout_zip_history_conflict_and_reimport(self) -> None:
        gw = UnifiedPluginGateway(self.state_root)
        self.addCleanup(gw.shutdown)
        app = App(FRONTEND_DIR, services={
            "plugin_gateway": gw,
            "migration_auth": lambda _req: dict(self.identity),
        })
        register_migration_feature(app)

        def post(action, body):
            try:
                status, response = app.handle(Request(
                    method="POST", path=f"/api/features/migration/{action}", query={},
                    headers={}, json=body, body=b"",
                ))
            except ApiError as exc:
                return exc.status, {"error": exc.code}
            return status, response if isinstance(response, dict) else json.loads(response.body)

        archive = self.roots_dir / "takeout.zip"
        entry_name = "Takeout/My Activity/Gemini Apps/MyActivity.json"
        activity = [{"title": "Prompted Hello", "time": "2026-12-01T01:02:03Z", "subtitles": [{
            "name": "password: \"example phrase with spaces\"",
        }]}]
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            bundle.writestr(entry_name, json.dumps(activity))
        request = {"source_path": str(archive), "source_type": "gemini"}
        self.assertEqual(post("parse-import", {**request, "allowed_roots": [str(self.roots_dir)]})[0], 403)
        app.services["migration_allowed_roots"] = [self.roots_dir]
        credential_file = self.roots_dir / "auth.json"
        credential_file.write_text('{"credentials": ["example fixture value"]}', encoding="utf-8")
        self.assertEqual(post("parse-import", {"source_path": str(credential_file), "source_type": "quick-memory"})[0], 403)
        self.assertEqual(post("scan", {"client_specs": [{"path": str(credential_file)}]})[0], 403)

        def plan_archive():
            status, scan = post("parse-import", request)
            self.assertEqual(status, 200, scan)
            self.assertNotIn("example phrase", json.dumps(scan))
            status, plan = post("plan", {"scan_id": scan["scan_id"]})
            self.assertEqual(status, 200, plan)
            return plan

        original = plan_archive()
        status, imported = post("apply", {"plan": original, "install_approved": True})
        self.assertEqual(status, 200, imported)
        self.assertTrue(imported["ok"])
        destination = list_imported_chat_history(app.services, self.identity)
        self.assertEqual([msg["text"] for msg in destination[0]["messages"]], ["Hello", "[REDACTED]"])

        activity[0]["title"] = "Prompted Changed"
        with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
            bundle.writestr(entry_name, json.dumps(activity))
        changed = plan_archive()
        status, rejected = post("apply", {"plan": changed, "install_approved": True})
        self.assertEqual(status, 200, rejected)
        self.assertFalse(rejected["ok"])
        self.assertEqual(rejected["error"]["code"], "E_EXISTING_CONFLICT")
        self.assertEqual(list_imported_chat_history(app.services, self.identity), destination)

        self.assertTrue(post("rollback", {"migration_id": imported["migration_id"]})[1]["ok"])
        self.assertTrue(post("apply", {"plan": changed, "install_approved": True})[1]["ok"])
        self.assertEqual(list_imported_chat_history(app.services, self.identity)[0]["messages"][0]["text"], "Changed")

        with ZipFile(archive, "w") as bundle:
            bundle.writestr("../" + entry_name, json.dumps(activity))
        self.assertEqual(post("parse-import", request)[0], 400)

    def test_mimi_onboarding_post_setup_shortcut_gating(self) -> None:
        """Verify first-run onboarding migration shortcut unlocks ONLY AFTER model & execution env config."""
        ob_root = self.tmp_dir / "onboarding_state"
        ob_root.mkdir(mode=0o700, parents=True)
        flow = FirstRunFlow(ob_root)

        before = flow.get_post_setup_migration_shortcut()
        self.assertFalse(before["available"])
        self.assertEqual(before["reason"], "model_and_environment_configuration_required")

        flow.select_mode("byok", "local", provider="openai", model="gpt-4o-mini")
        after = flow.get_post_setup_migration_shortcut()
        self.assertTrue(after["available"])
        self.assertEqual(after["canonical_route"], "settings.personalization.import_and_migration")
        self.assertEqual(after["component"], "personal_migration")


if __name__ == "__main__":
    unittest.main()
