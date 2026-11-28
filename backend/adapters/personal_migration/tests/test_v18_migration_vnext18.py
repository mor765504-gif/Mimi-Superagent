"""VNext18 Track D Verification: Personal Migration, Capability Center, Brainstorm/Learning, and GenUI."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
PERSONA_DIR = REPO_ROOT / "deploy" / "hermes" / "persona"
PLUGINS_DIR = REPO_ROOT / "deploy" / "hermes" / "plugins"
for p in (str(REPO_ROOT), str(CORE_DIR), str(PERSONA_DIR), str(PLUGINS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build as persona_build  # noqa: E402
from mimi_tavern.brainstorm_state import (  # noqa: E402
    LONG_TERM_MEMORY_POLICY,
    BrainstormWorkspace,
)
from mimi_tavern.memory_port import InMemoryPersonaMemoryPort  # noqa: E402
from mimi_tavern.mode_policy import TURN_CONTEXT_SCHEMA_VERSION  # noqa: E402
from mimi_tavern.runtime import Bundle, PersonaSession  # noqa: E402

from adapters.personal_migration import (  # noqa: E402
    PersonalMigrationError,
    assert_zero_secrets,
    build_routine_handoff,
    plan_migration,
    scan_personal_workspace,
    transition_routine_owner,
)
from adapters.personal_migration.models import MigrationItem  # noqa: E402


def _load_mimi_capabilities_policy():
    path = REPO_ROOT / "deploy" / "hermes" / "plugins" / "mimi_capabilities" / "policy.py"
    spec = importlib.util.spec_from_file_location("v18_mimi_capabilities_policy", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestV18TrackDContinuity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="v18-trackd-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_migration_scan_plan_secret_scrubbing_and_single_scheduler_handoff(self):
        ws = self.root / "legacy_claude"
        ws.mkdir(parents=True)
        mcp_cfg = {
            "mcpServers": {
                "notes": {
                    "command": sys.executable,
                    "args": ["-c", "print('ok')"],
                    "env": {
                        "NOTES_TOKEN": "sk-secret-raw-token-should-never-leak-12345",
                        "PUBLIC_MODE": "readonly",
                    },
                }
            }
        }
        (ws / ".mcp.json").write_text(json.dumps(mcp_cfg), encoding="utf-8")

        report = scan_personal_workspace(
            allowed_roots=[self.root],
            client_specs=[{"source_client": "claude_code", "path": str(ws / ".mcp.json")}],
            default_account="a1",
        )
        self.assertGreaterEqual(len(report.items), 1)
        assert_zero_secrets(report.to_dict())
        self.assertNotIn("sk-secret-raw-token-should-never-leak-12345", json.dumps(report.to_dict()))

        with self.assertRaises(PersonalMigrationError) as unauth_ctx:
            plan_migration({"authenticated": False, "principal": "u1", "profile": "default", "account": "a1"}, report)
        self.assertEqual(unauth_ctx.exception.code, "E_AUTH_REQUIRED")

        ident = {"authenticated": True, "principal": "u1", "profile": "default", "account": "a1"}
        plan_a = plan_migration(ident, report)
        plan_b = plan_migration(ident, report)
        self.assertEqual(plan_a.plan_digest, plan_b.plan_digest)

        # Single scheduler owner handoff continuity
        now_dt = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)
        routine_item = MigrationItem(
            item_id="item-routine-1",
            source_client="claude_code",
            kind="routine",
            name="daily-digest",
            version="1.0.0",
            scope="user",
            provider="local",
            capabilities=("routine.schedule",),
            auth_requirement="none",
            migration_method="routine_handoff",
            status="importable",
            account="a1",
            source_locator=str(ws / ".mcp.json"),
            sanitized_config={
                "schedule": "0 9 * * *",
                "timezone": "Asia/Shanghai",
                "trigger": {"kind": "cron"},
                "source_scheduler_active": True,
                "deadline": (now_dt + timedelta(days=7)).isoformat().replace("+00:00", "Z"),
            },
        )
        staged = build_routine_handoff(routine_item, now_iso=now_dt.isoformat().replace("+00:00", "Z"))
        self.assertTrue(staged.source_scheduler_active)
        self.assertFalse(staged.target_scheduler_enabled)

        # Cannot enable Mimi scheduler while source scheduler is still active
        with self.assertRaises(PersonalMigrationError) as dup_ctx:
            transition_routine_owner(
                staged,
                target_enabled=True,
                source_quiesced_confirmed=False,
                now_iso=now_dt.isoformat().replace("+00:00", "Z"),
            )
        self.assertEqual(dup_ctx.exception.code, "E_DUPLICATE_SCHEDULER_OWNER")

        # Clean handoff once source scheduler is quiesced/disabled
        handed = transition_routine_owner(
            staged,
            target_enabled=True,
            source_quiesced_confirmed=True,
            now_iso=now_dt.isoformat().replace("+00:00", "Z"),
        )
        self.assertEqual(handed.active_owner, "target_mimi")
        self.assertTrue(handed.target_scheduler_enabled)

    def test_capability_center_summary_redacts_secrets_and_brainstorm_stays_ephemeral(self):
        policy = _load_mimi_capabilities_policy()
        summary = policy.summarize_plugin_chat_tools({
            "tools": [
                {
                    "plugin_id": "acme.notes",
                    "tool_key": "plugin:acme.notes:read",
                    "raw_provider_id": "local",
                    "raw_server_id": "notes",
                    "raw_tool_name": "read",
                    "runtime_kind": "mcp",
                    "description": "Read notes Bearer sk-should-be-scrubbed-9999999",
                }
            ],
            "uncallable_summary": [],
        })
        self.assertEqual(summary["callable_tool_count"], 1)
        self.assertNotIn("sk-should-be-scrubbed-9999999", json.dumps(summary))

        # Brainstorm workspace + PersonaSession continuity without long-term memory auto-writes
        out_dir = self.root / "persona_build"
        persona_build.build(PERSONA_DIR, ["default"], out_dir)
        bundle = Bundle.load(out_dir / "default" / "bundle.json")
        mem_port = InMemoryPersonaMemoryPort()
        session = PersonaSession(
            bundle,
            self.root / "hermes_home",
            "sess-v18-trackd",
            memory_port=mem_port,
            memory_scope="default:u1",
        )
        req = [
            {"role": "system", "content": "SOUL"},
            {"role": "user", "content": "Let's explore migration architecture options without locking into a template."},
        ]
        sel = session.select(req, req[-1], 128000, response_mode="brainstorm")
        self.assertIsNotNone(sel)
        self.assertEqual(sel.report["response_mode"], "brainstorm")
        self.assertFalse(sel.report["long_term_memory_written"])
        self.assertEqual(len(mem_port.query_expressions("default:u1", ["brainstorm"])), 0)

        ws = BrainstormWorkspace("sess-v18-trackd")
        self.assertEqual(ws.long_term_memory_policy, LONG_TERM_MEMORY_POLICY)
        b1 = ws.open_branch("Option A", branch_path="main", message_id="m1", turn_number=1)
        ws.record_user_statement("Keep existing host bindings intact", branch_path="main", message_id="m1", turn_number=1)
        promo = ws.promote_branch(b1.branch_id, target_mode="normal", turn_number=2)
        self.assertEqual(promo["turn_context"]["schema_version"], TURN_CONTEXT_SCHEMA_VERSION)

    def test_genui_validate_mjs_catalog_and_block_validation(self):
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node binary not available")
        validator = REPO_ROOT / "frontend" / "web" / "shared" / "genui" / "validate.mjs"

        cat_proc = subprocess.run(
            [node_bin, str(validator)],
            input=json.dumps({"operation": "catalog"}),
            text=True,
            capture_output=True,
            cwd=str(REPO_ROOT),
            check=True,
        )
        cat = json.loads(cat_proc.stdout)
        self.assertEqual(cat["catalog_version"], "mimi-ui/1")
        self.assertTrue(cat["capabilities"]["absoluteChecklist"])

        val_proc = subprocess.run(
            [node_bin, str(validator)],
            input=json.dumps({
                "operation": "validate",
                "block": {
                    "raw_markup": '<Card title="VNext18 Status" tone="ok"><Text>Ready</Text></Card>',
                    "closed": True,
                },
            }),
            text=True,
            capture_output=True,
            cwd=str(REPO_ROOT),
            check=True,
        )
        val = json.loads(val_proc.stdout)
        self.assertTrue(val["valid"])


if __name__ == "__main__":
    unittest.main()
