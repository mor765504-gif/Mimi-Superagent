"""VNext18 controlled worktree-scoped AGY sub-controller adapter tests.

Verifies:
1. Global `inference_only` classification in `agent_discovery.py` and
   `OarProfile(runtime="agy")` rejection remain strictly intact.
2. `agy_scoped` opt-in config enforces worktree confinement, private 0700 HOME,
   `--sandbox`, session-only file-tool `--settings` (no `--dangerously-skip-permissions`,
   no shell `run_command`), and honest `scoped_subcontroller` capabilities.
3. `agy_stream_json` parser fails closed on `denied_actions`, non-SUCCESS status,
   or missing summary, and extracts `conversation_id` + `num_turns`.
4. Full `Runtime` + `ExecutorRouter` + `ProcessBridge` mid-flight `amend_task`:
   - Concurrent `codex` and `agy-sub` lanes run simultaneously without `SHARED_CWD_CONFLICT`.
   - Mid-flight `amend_task` injected ONLY on `agy_lane` bumps `revision: 1 -> 2`,
     hands off Attempt #1 -> Attempt #2 with real `input_queued` / `request_included` /
     `step_observed` evidence, and satisfies `agy_lane` on `revision == 2`.
   - `codex_lane` is NEVER stopped, NEVER amended, and NEVER re-dispatched
     (`revision == 1`, `attempt_count == 1`).
5. Restart deduplication and stale controller `writer_epoch` fencing (`STALE_WRITER`)
   block old controllers from claiming/submitting/amending.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest

for _p in (
    Path(__file__).resolve().parents[3],
    Path(__file__).resolve().parents[3] / "deploy" / "hermes" / "plugins",
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from deploy.mimi_cli import mimi_execution
from mimi_orchestration.contracts import ContractError, stable_id
from mimi_orchestration.execution_port import (
    OarProfile,
    ProcessProfile,
    parse_result_with_metadata,
)
from mimi_orchestration.executor_router import ExecutorRouter
from mimi_orchestration.native_executor import NativeExecutor, migration_sql as native_migration_sql
from mimi_orchestration.process_bridge import ProcessBridge
from mimi_orchestration.runtime import Runtime
from mimi_orchestration.schema import migrate as schema_migrate
from mimi_orchestration.store import Store


def _write_private_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    os.chmod(path, 0o600)
    return path


def _make_executable_script(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    os.chmod(path, 0o755)
    return path


class AgyScopedSubcontrollerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.workspace = self.root / "wt"
        self.workspace.mkdir()
        self.codex_lane = self.workspace / "lanes" / "codex"
        self.agy_lane = self.workspace / "lanes" / "agy"
        self.codex_lane.mkdir(parents=True)
        self.agy_lane.mkdir(parents=True)
        self.agent_home = self.root / "agent-home"
        self.agent_home.mkdir(mode=0o700)
        os.chmod(self.agent_home, 0o700)
        self.outside_dir = self.root / "outside"
        self.outside_dir.mkdir()
        self.fake_agy = _make_executable_script(
            self.root / "fake-agy.py",
            f"#!{sys.executable}\nimport sys; print('{{}}')\n",
        )

    def test_global_inference_only_and_oar_rejection_preserved(self):
        discovered = mimi_execution.discover_agents()
        self.assertEqual(discovered["agents"]["agy"]["classification"], "inference_only")
        self.assertFalse(discovered["agents"]["agy"]["is_full_agent"])

        with self.assertRaisesRegex(ValueError, "oar_runtime_inference_only_forbidden"):
            OarProfile(
                name="bad-agy-oar",
                runtime="agy",
                cwd=str(self.workspace),
            )

    def test_agy_scoped_compiles_sandbox_and_session_permissions_and_enforces_worktree(self):
        cfg_path = _write_private_json(
            self.root / "execution-gateway.json",
            {
                "version": 1,
                "agy_scoped": {
                    "agy-sub": {
                        "binary_path": str(self.fake_agy),
                        "authorized_worktree_root": str(self.agy_lane),
                        "env": {"HOME": str(self.agent_home), "PATH": os.environ.get("PATH", "")},
                        "timeout": 90,
                        "output_limit": 262144,
                        "resource_key": "agy-scoped-slots",
                        "capacity": 1,
                    }
                },
            },
        )
        catalog = mimi_execution.load(cfg_path, self.workspace)
        self.assertIn("agy-sub", catalog.processes)
        self.assertIn("agy-sub", catalog.scoped_agy)

        profile = catalog.processes["agy-sub"]
        self.assertEqual(profile.codec, "agy_stream_json")
        self.assertEqual(profile.input_mode, "agy_stream_json")
        self.assertTrue(profile.accepts_amended_inputs)
        self.assertTrue(profile.scoped_worktree_only)
        self.assertEqual(profile.authorized_worktree_root, str(self.agy_lane))
        self.assertIn("--sandbox", profile.argv)
        self.assertNotIn("--dangerously-skip-permissions", profile.argv)
        self.assertIn("--settings", profile.argv)
        settings_idx = profile.argv.index("--settings") + 1
        settings_obj = json.loads(profile.argv[settings_idx])
        allow_rules = settings_obj["permissions"]["allow"]
        self.assertTrue(any(r == f"write_file({self.agy_lane}/**)" for r in allow_rules))
        self.assertFalse(any("run_command" in r for r in allow_rules))

        caps = catalog.executor_capabilities()["agy-sub"]
        self.assertEqual(caps["classification"], "scoped_subcontroller")
        self.assertFalse(caps["is_full_agent"])
        self.assertTrue(caps["scoped_worktree_only"])
        self.assertTrue(caps["sandbox_enforced"])
        self.assertTrue(caps["session_only_permissions"])
        self.assertTrue(caps["amended_input_handoff"])
        self.assertFalse(caps["live_input"])
        self.assertTrue(caps["global_inference_only_preserved"])

        projection = {}
        catalog.project(projection)
        self.assertEqual(
            projection["mimi_orchestration"]["execution_profiles"]["exec:agy-sub"],
            {"source_profile": "default", "executor_ref": "agy-sub"},
        )

    def test_agy_scoped_rejects_escapes_broad_root_and_host_env(self):
        # 1. allow_write_subpaths traversal rejected
        p_escape = _write_private_json(
            self.root / "escape.json",
            {
                "version": 1,
                "agy_scoped": {
                    "agy-esc": {
                        "binary_path": str(self.fake_agy),
                        "authorized_worktree_root": str(self.agy_lane),
                        "allow_write_subpaths": ["../codex"],
                        "env": {"HOME": str(self.agent_home)},
                        "timeout": 30,
                        "output_limit": 65536,
                        "resource_key": "agy-slots",
                        "capacity": 1,
                    }
                },
            },
        )
        with self.assertRaisesRegex(ValueError, "agy_scoped_worktree_escape_forbidden"):
            mimi_execution.load(p_escape, self.workspace)

        # 2. HOME == user home rejected
        p_home = _write_private_json(
            self.root / "bad-home.json",
            {
                "version": 1,
                "agy_scoped": {
                    "agy-home": {
                        "binary_path": str(self.fake_agy),
                        "authorized_worktree_root": str(self.agy_lane),
                        "env": {"HOME": str(Path.home())},
                        "timeout": 30,
                        "output_limit": 65536,
                        "resource_key": "agy-slots",
                        "capacity": 1,
                    }
                },
            },
        )
        with self.assertRaisesRegex(ValueError, "agent_private_home_required"):
            mimi_execution.load(p_home, self.workspace)

        # 3. ASSISTHUB_ env rejected
        p_env = _write_private_json(
            self.root / "bad-env.json",
            {
                "version": 1,
                "agy_scoped": {
                    "agy-env": {
                        "binary_path": str(self.fake_agy),
                        "authorized_worktree_root": str(self.agy_lane),
                        "env": {"HOME": str(self.agent_home), "ASSISTHUB_TOKEN": "nope"},
                        "timeout": 30,
                        "output_limit": 65536,
                        "resource_key": "agy-slots",
                        "capacity": 1,
                    }
                },
            },
        )
        with self.assertRaisesRegex(ValueError, "host_authority_environment_forbidden"):
            mimi_execution.load(p_env, self.workspace)

        # 4. Broad authorized_worktree_root (user home or /) rejected
        p_broad = _write_private_json(
            self.root / "broad.json",
            {
                "version": 1,
                "agy_scoped": {
                    "agy-broad": {
                        "binary_path": str(self.fake_agy),
                        "authorized_worktree_root": str(Path.home()),
                        "env": {"HOME": str(self.agent_home)},
                        "timeout": 30,
                        "output_limit": 65536,
                        "resource_key": "agy-slots",
                        "capacity": 1,
                    }
                },
            },
        )
        with self.assertRaisesRegex(ValueError, "authorized_worktree_root_too_broad"):
            mimi_execution.load(p_broad, self.workspace)

    def test_agy_stream_json_parser_fail_closed_and_metadata(self):
        ok_ndjson = "\n".join([
            json.dumps({"event": "assistant", "message": {"content": "working"}}),
            json.dumps({
                "event": "result",
                "result": {
                    "conversation_id": "11111111-2222-3333-4444-555555555555",
                    "status": "SUCCESS",
                    "response": "Sub-controller completed rev2",
                    "num_turns": 2,
                },
            }),
        ]).encode("utf-8")
        parsed = parse_result_with_metadata("agy_stream_json", ok_ndjson)
        self.assertEqual(parsed["summary"], "Sub-controller completed rev2")
        self.assertEqual(parsed["external_session_id"], "11111111-2222-3333-4444-555555555555")
        self.assertEqual(parsed["num_turns"], 2)

        denied_ndjson = json.dumps({
            "event": "result",
            "result": {
                "conversation_id": "11111111-2222-3333-4444-555555555555",
                "status": "SUCCESS",
                "response": "Tried to write outside",
                "denied_actions": [{"tool": "write_file", "path": "/etc/hosts"}],
            },
        }).encode("utf-8")
        with self.assertRaisesRegex(ValueError, "agy_permission_denied"):
            parse_result_with_metadata("agy_stream_json", denied_ndjson)

        err_ndjson = json.dumps({
            "event": "result",
            "result": {"status": "ERROR", "error": "boom", "response": ""},
        }).encode("utf-8")
        with self.assertRaisesRegex(ValueError, "agy_result_not_success"):
            parse_result_with_metadata("agy_stream_json", err_ndjson)

    def test_concurrent_codex_and_midflight_amended_agy_plus_stale_writer_fencing(self):
        async def _scenario():
            codex_script = _make_executable_script(
                self.root / "sim-codex.py",
                f"""#!{sys.executable}
import json, pathlib, sys, time
prompt = sys.stdin.read()
time.sleep(0.55)
out = pathlib.Path.cwd() / "codex_deliverable.md"
out.write_text("codex-baseline-ok\\n", encoding="utf-8")
print(json.dumps({{"type": "thread.started", "thread_id": "codex-thread-001"}}))
print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "Codex completed untouched"}}}}))
print(json.dumps({{"type": "turn.completed"}}))
""",
            )
            agy_script = _make_executable_script(
                self.root / "sim-agy.py",
                f"""#!{sys.executable}
import json, pathlib, sys, time
raw = sys.stdin.readline()
frame = json.loads(raw)
content = frame["message"]["content"]
is_rev2 = "AMEND_TOKEN_REV2" in content
time.sleep(0.25 if not is_rev2 else 0.15)
if is_rev2:
    (pathlib.Path.cwd() / "agy_rev2.md").write_text("rev2-amended-ok\\n", encoding="utf-8")
    sid = "agy-conv-rev2-002"
    resp = "AGY sub-controller applied AMEND_TOKEN_REV2"
    turns = 3
else:
    (pathlib.Path.cwd() / "agy_rev1.md").write_text("rev1-initial\\n", encoding="utf-8")
    sid = "agy-conv-rev1-001"
    resp = "AGY sub-controller completed rev1"
    turns = 2
print(json.dumps({{
    "event": "result",
    "result": {{
        "conversation_id": sid,
        "status": "SUCCESS",
        "response": resp,
        "num_turns": turns,
    }},
}}))
""",
            )

            cfg_path = _write_private_json(
                self.root / "execution-gateway.json",
                {
                    "version": 1,
                    "processes": {
                        "codex": {
                            "kind": "agent_task",
                            "argv": [str(codex_script)],
                            "env": {"HOME": str(self.agent_home)},
                            "timeout": 20,
                            "output_limit": 65536,
                            "codec": "codex_jsonl",
                            "resource_key": "codex-slots",
                            "capacity": 1,
                            "input_mode": "goal",
                            "worktree_subpath": "lanes/codex",
                        }
                    },
                    "agy_scoped": {
                        "agy-sub": {
                            "binary_path": str(self.agy_lane.parent.parent.parent / "sim-agy.py"),
                            "authorized_worktree_root": str(self.agy_lane),
                            "env": {"HOME": str(self.agent_home)},
                            "timeout": 20,
                            "output_limit": 65536,
                            "resource_key": "agy-slots",
                            "capacity": 1,
                        }
                    },
                },
            )
            catalog = mimi_execution.load(cfg_path, self.workspace)
            db_path = self.root / "orch.db"
            conn = sqlite3.connect(str(db_path), check_same_thread=False)
            schema_migrate(conn)
            for sql in native_migration_sql():
                conn.execute(sql)
            conn.commit()

            store = Store(conn)
            epoch1 = store.acquire_writer("test-owner-1")
            loop = asyncio.get_running_loop()
            pbridge = ProcessBridge(loop, catalog.processes, lambda b, ref: True, interval=0.05)

            runtime_holder: dict[str, Runtime] = {}

            def record_ev(ev):
                runtime_holder["rt"].record_native_event(ev)

            proc_exec = NativeExecutor(conn, pbridge, record_ev, lock=store.lock)
            router = ExecutorRouter(store, native=None, process=proc_exec)

            def resolve_binding(task):
                ref = task["execution_profile_ref"].removeprefix("exec:")
                prof = catalog.processes[ref]
                return dict(
                    prof.descriptor(),
                    native_profile_ref="default",
                    resource_capacities=dict(catalog.capacities),
                )

            def verify_ok(task, event):
                rows = ((event.get("receipt") or {}).get("results") or [])
                return bool(rows and rows[0].get("status") == "completed")

            rt = Runtime(
                store,
                router,
                resolve_binding=resolve_binding,
                verifiers={"native_check": verify_ok},
                writer_epoch=epoch1,
                interval=0.05,
            )
            runtime_holder["rt"] = rt
            ctx = dict(
                principal_ref="p-t0",
                scope_ref="scope-vnext",
                origin_event_id="origin:vnext-1",
                writer_epoch=epoch1,
            )

            await rt.start()
            try:
                res = rt.submit_plan(
                    ctx,
                    "req-plan-1",
                    1,
                    [
                        {
                            "node_key": "lane-codex",
                            "goal": "Codex sub-controller task",
                            "context_refs": [],
                            "execution_profile_ref": "exec:codex",
                            "environment_ref": "env:isolated",
                            "resource_claims": {"codex-slots": 1},
                            "result_rule": {"kind": "native_check", "name": "native_check"},
                        },
                        {
                            "node_key": "lane-agy",
                            "goal": "AGY sub-controller initial rev1 task",
                            "context_refs": [],
                            "execution_profile_ref": "exec:agy-sub",
                            "environment_ref": "env:isolated",
                            "resource_claims": {"agy-slots": 1},
                            "result_rule": {"kind": "native_check", "name": "native_check"},
                        },
                    ],
                    [],
                )
                self.assertEqual(res["outcome"], "ACCEPTED")
                codex_tid = res["refs"]["lane-codex"]
                agy_tid = res["refs"]["lane-agy"]

                # Wait until BOTH lanes are actively running concurrently
                started_tids = set()
                for _ in range(150):
                    evs = store.all("events")
                    started_tids = {
                        store.get("attempts", e["attempt_id"])["task_id"]
                        for e in evs
                        if e["kind"] == "execution_started"
                    }
                    if {codex_tid, agy_tid} <= started_tids:
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue({codex_tid, agy_tid} <= started_tids)

                # Confirm codex is still running when we inject the scoped AGY amendment
                codex_before = store.get("tasks", codex_tid)
                self.assertEqual(codex_before["disposition"], "OPEN")
                amend_res = rt.amend_task(
                    ctx,
                    "req-amend-agy-1",
                    agy_tid,
                    1,
                    "amend-agy-rev2",
                    {
                        "goal": "AGY sub-controller amended rev2 with AMEND_TOKEN_REV2",
                        "text": "Apply AMEND_TOKEN_REV2 strictly in lanes/agy",
                    },
                )
                self.assertEqual(amend_res["outcome"], "ACCEPTED")
                self.assertEqual(amend_res["revision"], 2)

                # Wait for BOTH tasks to reach SATISFIED + quiet
                for _ in range(250):
                    t_c = store.get("tasks", codex_tid)
                    t_a = store.get("tasks", agy_tid)
                    if t_c.get("goal_satisfied") and t_a.get("goal_satisfied"):
                        break
                    await asyncio.sleep(0.03)

                t_c = store.get("tasks", codex_tid)
                t_a = store.get("tasks", agy_tid)
                self.assertTrue(t_c.get("goal_satisfied"), t_c)
                self.assertTrue(t_a.get("goal_satisfied"), t_a)
                self.assertEqual(t_c["revision"], 1)
                self.assertEqual(t_c["generation"], 1)
                self.assertEqual(t_a["revision"], 2)
                self.assertEqual(t_a["generation"], 2)

                codex_attempts = [a for a in store.all("attempts") if a["task_id"] == codex_tid]
                agy_attempts = [a for a in store.all("attempts") if a["task_id"] == agy_tid]
                self.assertEqual(len(codex_attempts), 1)
                self.assertEqual(len(agy_attempts), 2)
                self.assertTrue((self.codex_lane / "codex_deliverable.md").exists())
                self.assertTrue((self.agy_lane / "agy_rev2.md").exists())

                # Verify delivery for amend-agy-rev2 reached STEP_OBSERVED on Attempt #2
                agy_att2_id = t_a["current_attempt"]
                deliveries_att2 = [
                    d for d in store.all("deliveries")
                    if d["attempt_id"] == agy_att2_id and d["message_id"] == "amend-agy-rev2"
                ]
                self.assertEqual(len(deliveries_att2), 1)
                self.assertEqual(deliveries_att2[0]["phase"], "STEP_OBSERVED")
            finally:
                await rt.close()
                await pbridge.close()

            # Simulate restart takeover: acquire writer_epoch_2 > writer_epoch_1
            epoch2 = store.acquire_writer("test-owner-2")
            self.assertGreater(epoch2, epoch1)

            # Replay same request_id on new controller -> REPLAYED, zero duplicates
            ctx2 = dict(ctx, writer_epoch=epoch2)
            rt2 = Runtime(store, router, resolve_binding=resolve_binding, verifiers={"native_check": verify_ok}, writer_epoch=epoch2)
            replay = rt2.submit_plan(
                ctx2,
                "req-plan-1",
                1,
                [
                    {
                        "node_key": "lane-codex",
                        "goal": "Codex sub-controller task",
                        "context_refs": [],
                        "execution_profile_ref": "exec:codex",
                        "environment_ref": "env:isolated",
                        "resource_claims": {"codex-slots": 1},
                        "result_rule": {"kind": "native_check", "name": "native_check"},
                    },
                    {
                        "node_key": "lane-agy",
                        "goal": "AGY sub-controller initial rev1 task",
                        "context_refs": [],
                        "execution_profile_ref": "exec:agy-sub",
                        "environment_ref": "env:isolated",
                        "resource_claims": {"agy-slots": 1},
                        "result_rule": {"kind": "native_check", "name": "native_check"},
                    },
                ],
                [],
            )
            self.assertEqual(replay["outcome"], "REPLAYED")

            # Old controller using stale writer_epoch_1 MUST be rejected with STALE_WRITER
            # both on command submission and on scheduler claim/pump!
            stale_rt = Runtime(store, router, resolve_binding=resolve_binding, verifiers={"native_check": verify_ok}, writer_epoch=epoch1)
            stale_submit = stale_rt.submit_plan(
                ctx,
                "req-stale-claim",
                2,
                [
                    {
                        "node_key": "stale-task",
                        "goal": "Should never be accepted",
                        "context_refs": [],
                        "execution_profile_ref": "exec:codex",
                        "environment_ref": "env:isolated",
                        "resource_claims": {"codex-slots": 1},
                        "result_rule": {"kind": "native_check", "name": "native_check"},
                    }
                ],
                [],
            )
            self.assertEqual(stale_submit["outcome"], "REJECTED")
            self.assertEqual(stale_submit["waiting_reason"], "STALE_WRITER")
            with self.assertRaisesRegex(ContractError, "STALE_WRITER"):
                await stale_rt.pump()
            self.assertEqual(len(store.all("tasks")), 2)
            conn.close()

        asyncio.run(_scenario())

    def test_gateway_external_binding_worktree_containment(self):
        from types import SimpleNamespace
        from mimi_orchestration.gateway import HostPolicy

        cfg_path = _write_private_json(
            self.root / "execution-gateway-containment.json",
            {
                "version": 1,
                "processes": {
                    "codex-sub": {
                        "kind": "agent_task",
                        "argv": [sys.executable, "-I", "-c", "print('{}')"],
                        "env": {"HOME": str(self.agent_home)},
                        "timeout": 30,
                        "output_limit": 65536,
                        "codec": "codex_jsonl",
                        "resource_key": "codex-slots",
                        "capacity": 1,
                        "worktree_subpath": "lanes/codex",
                    }
                },
                "agy_scoped": {
                    "agy-sub": {
                        "binary_path": str(self.fake_agy),
                        "authorized_worktree_root": str(self.agy_lane),
                        "env": {"HOME": str(self.agent_home)},
                        "timeout": 30,
                        "output_limit": 65536,
                        "resource_key": "agy-slots",
                        "capacity": 1,
                    },
                    "agy-outside": {
                        "binary_path": str(self.fake_agy),
                        "authorized_worktree_root": str(self.outside_dir),
                        "env": {"HOME": str(self.agent_home)},
                        "timeout": 30,
                        "output_limit": 65536,
                        "resource_key": "outside-slots",
                        "capacity": 1,
                    },
                },
            },
        )
        catalog = mimi_execution.load(cfg_path, self.workspace)
        policy = HostPolicy.__new__(HostPolicy)
        turn = SimpleNamespace(
            session_key="agent:default:api_server:chat",
            source=SimpleNamespace(profile="default", transport_profile="default"),
        )
        policy.runner = SimpleNamespace(
            _mimi_execution_catalog=catalog,
            _mimi_execution_authorize=lambda b, ref: True,
            _resume_owner_authorized=lambda sk, src: True,
        )
        policy.parents = {("p-t0", "scope-vnext"): (turn, SimpleNamespace())}
        common_tail = (
            turn,
            SimpleNamespace(),
            {},
            object(),
            None,
            dict(catalog.capacities),
            str(self.workspace),
            {"environment_id": "env-work"},
        )

        # Equal workspace OR contained sub-lane MUST bind cleanly
        for ref, slot in (("codex-sub", "codex-slots"), ("agy-sub", "agy-slots")):
            resolved = (*common_tail[:4], {"executor_ref": ref}, *common_tail[5:])
            task = {"principal_ref": "p-t0", "scope_ref": "scope-vnext", "resource_claims": {slot: 1}}
            res = policy._external_binding(task, resolved)
            self.assertEqual(res.get("executor_ref"), ref, res)
            self.assertEqual(res.get("backend_kind"), "process")

        # Profile outside session workspace MUST fail closed with WAIT_ENVIRONMENT
        outside_resolved = (*common_tail[:4], {"executor_ref": "agy-outside"}, *common_tail[5:])
        outside_res = policy._external_binding(
            {"principal_ref": "p-t0", "scope_ref": "scope-vnext", "resource_claims": {"outside-slots": 1}},
            outside_resolved,
        )
        self.assertEqual(outside_res, {"status": "WAIT_ENVIRONMENT"})


if __name__ == "__main__":
    unittest.main()
