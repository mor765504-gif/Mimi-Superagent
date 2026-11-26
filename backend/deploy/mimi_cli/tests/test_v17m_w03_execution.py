"""V17M-W03 tests for `deploy/mimi_cli/mimi_execution.py` catalog, OAR/process config, and CLI discovery."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest

for _p in (
    Path(__file__).resolve().parents[3],
    Path(__file__).resolve().parents[3] / "deploy" / "hermes" / "plugins",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from deploy.mimi_cli import mimi_execution


def _write_private_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(path, 0o600)
    return path


class MimiExecutionV17MW03Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.seat_root = self.root / "seats"
        self.seat_root.mkdir()
        self.agent_home = self.root / "agent-home"
        self.agent_home.mkdir(mode=0o700)
        os.chmod(self.agent_home, 0o700)

    def test_load_projects_process_oar_and_inference_with_honest_capabilities(self):
        cfg_path = _write_private_json(self.root / "execution-gateway.json", {
            "version": 1,
            "processes": {
                "claude-proc": {
                    "kind": "agent_task",
                    "argv": [sys.executable, "-I", "-c", "print('{}')"],
                    "env": {"HOME": str(self.agent_home)},
                    "timeout": 30,
                    "output_limit": 65536,
                    "codec": "claude_json",
                    "resource_key": "agent-slots",
                    "capacity": 2,
                    "input_mode": "json",
                    "resume_args": ["--resume", "{session_id}"],
                    "seat_workdir_root": str(self.seat_root),
                    "mcp_tool_scopes": ["plugin:docs"],
                },
            },
            "oar": {
                "oar-claude": {
                    "runtime": "claude",
                    "timeout": 120,
                    "resource_key": "oar-slots",
                    "capacity": 2,
                    "live_input": True,
                    "seat_workdir_root": str(self.seat_root),
                    "mcp_tool_scopes": ["server:calendar"],
                },
            },
            "inference": {
                "agy-local": {
                    "socket": str(self.root / "agy.sock"),
                    "model": "gemini-3-flash",
                    "owner_uid": os.getuid(),
                    "timeout": 30,
                },
            },
        })

        catalog = mimi_execution.load(cfg_path, self.workspace)
        self.assertIn("claude-proc", catalog.processes)
        self.assertIn("oar-claude", catalog.oar)
        self.assertIn("agy-local", catalog.inference)
        self.assertEqual(
            catalog.capabilities,
            frozenset({("execution", "claude-proc"), ("execution", "oar-claude"), ("execution", "agy-local")}),
        )

        # Projection exports only public profile refs and resource capacities (no argv/env/sockets)
        projection = {}
        catalog.project(projection)
        orch = projection["mimi_orchestration"]
        self.assertEqual(
            orch["execution_profiles"]["exec:claude-proc"],
            {"source_profile": "default", "executor_ref": "claude-proc"},
        )
        self.assertEqual(
            orch["execution_profiles"]["exec:oar-claude"],
            {"source_profile": "default", "executor_ref": "oar-claude"},
        )
        self.assertNotIn("exec:agy-local", orch["execution_profiles"])
        self.assertEqual(orch["resource_capacities"], {"agent-slots": 2, "oar-slots": 2})

        # Honest per-executor capability matrix
        caps = catalog.executor_capabilities()
        self.assertEqual(caps["claude-proc"]["classification"], "full_agent")
        self.assertFalse(caps["claude-proc"]["live_input"])
        self.assertTrue(caps["claude-proc"]["resume"])
        self.assertTrue(caps["claude-proc"]["isolated_seat_workdir"])
        self.assertTrue(caps["claude-proc"]["mcp_support"])

        self.assertEqual(caps["oar-claude"]["classification"], "full_agent")
        self.assertTrue(caps["oar-claude"]["live_input"])
        self.assertTrue(caps["oar-claude"]["resume"])
        self.assertTrue(caps["oar-claude"]["native_session_id"])

        self.assertEqual(caps["agy-local"]["classification"], "inference_only")
        self.assertFalse(caps["agy-local"]["is_full_agent"])
        self.assertFalse(caps["agy-local"]["live_input"])
        self.assertFalse(caps["agy-local"]["resume"])

    def test_load_rejects_live_input_process_agy_oar_and_wildcard_mcp_scopes(self):
        # 1. Process profile with live_input=True rejected
        p1 = _write_private_json(self.root / "bad-live.json", {
            "version": 1,
            "processes": {
                "bad": {
                    "kind": "tool_exec",
                    "argv": [sys.executable, "-I", "-c", "print('ok')"],
                    "env": {},
                    "timeout": 5,
                    "output_limit": 1024,
                    "codec": "text",
                    "resource_key": "slots",
                    "capacity": 1,
                    "live_input": True,
                }
            },
        })
        with self.assertRaisesRegex(ValueError, "process_live_input_unsupported"):
            mimi_execution.load(p1, self.workspace)

        # 2. OAR profile trying to run agy as full agent rejected
        p2 = _write_private_json(self.root / "bad-oar.json", {
            "version": 1,
            "oar": {
                "bad-agy": {
                    "runtime": "agy",
                    "timeout": 60,
                    "resource_key": "oar-slots",
                    "capacity": 1,
                }
            },
        })
        with self.assertRaisesRegex(ValueError, "oar_runtime_inference_only_forbidden"):
            mimi_execution.load(p2, self.workspace)

        # 3. Wildcard mcp_tool_scopes rejected
        p3 = _write_private_json(self.root / "bad-mcp.json", {
            "version": 1,
            "oar": {
                "oar-bad-scope": {
                    "runtime": "claude",
                    "timeout": 60,
                    "resource_key": "oar-slots",
                    "capacity": 1,
                    "mcp_tool_scopes": ["*"],
                }
            },
        })
        with self.assertRaisesRegex(ValueError, "MCP_SCOPE_INVALID"):
            mimi_execution.load(p3, self.workspace)

        # 4. Duplicate name across processes and oar rejected
        p4 = _write_private_json(self.root / "dup-name.json", {
            "version": 1,
            "processes": {
                "same": {
                    "kind": "tool_exec",
                    "argv": [sys.executable, "-I", "-c", "print('ok')"],
                    "env": {},
                    "timeout": 5,
                    "output_limit": 1024,
                    "codec": "text",
                    "resource_key": "p-slots",
                    "capacity": 1,
                }
            },
            "oar": {
                "same": {
                    "runtime": "claude",
                    "timeout": 60,
                    "resource_key": "o-slots",
                    "capacity": 1,
                }
            },
        })
        with self.assertRaisesRegex(ValueError, "duplicate_executor_name"):
            mimi_execution.load(p4, self.workspace)

    def test_authority_gate_and_host_discover_agents_entry(self):
        class FakeAuthority:
            def require(self, reference, capability):
                if reference != "ref-1" or capability != ("execution", "oar-claude"):
                    raise PermissionError("denied")
                return SimpleNamespace(profile="default")

        gate = mimi_execution.authority_gate(FakeAuthority(), "ref-1")
        self.assertTrue(gate({"native_profile_ref": "default"}, "oar-claude"))
        self.assertFalse(gate({"native_profile_ref": "other"}, "oar-claude"))
        self.assertFalse(gate({"native_profile_ref": "default"}, "unlisted"))

        discovered = mimi_execution.discover_agents()
        self.assertEqual(discovered["agents"]["agy"]["classification"], "inference_only")
        self.assertFalse(discovered["agents"]["agy"]["is_full_agent"])
        if shutil.which("codex"):
            self.assertTrue(discovered["agents"]["codex"]["installed"])
            self.assertTrue(discovered["agents"]["codex"]["is_full_agent"])


if __name__ == "__main__":
    unittest.main()
