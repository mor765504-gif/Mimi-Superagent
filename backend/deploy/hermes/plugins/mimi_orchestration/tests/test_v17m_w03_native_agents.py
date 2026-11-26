"""V17M-W03 tests: Host CLI Discovery, OAR+Process Router, Session Resume, Seat Isolation & Scoped MCP."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest

for _p in (
    Path(__file__).resolve().parents[5],
    Path(__file__).resolve().parents[5] / "core",
    Path(__file__).resolve().parents[2],
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from deploy.hermes.plugins.mimi_orchestration.agent_discovery import (
    DEFAULT_AGENT_TARGETS,
    DISCOVERY_CONTRACT_VERSION,
    discover_agent,
    discover_host_agents,
    is_full_agent_harness,
)
from deploy.hermes.plugins.mimi_orchestration.contracts import (
    ContractError,
    sanitize_seat_id,
    validate_mcp_tool_scopes,
    validate_session_id,
)
from deploy.hermes.plugins.mimi_orchestration.execution_port import (
    OarProfile,
    ProcessProfile,
    ScopedMcpBridge,
    WorkdirLeaseRegistry,
    parse_result_with_metadata,
    resolve_seat_workdir,
)
from deploy.hermes.plugins.mimi_orchestration.executor_router import ExecutorRouter
from deploy.hermes.plugins.mimi_orchestration.gateway import HostPolicy
from deploy.hermes.plugins.mimi_orchestration.native_executor import NativeExecutor
from deploy.hermes.plugins.mimi_orchestration.oar_adapter import OarAdapter, OarExecutorAdapter
from deploy.hermes.plugins.mimi_orchestration.process_bridge import ProcessBridge
from deploy.hermes.plugins.mimi_orchestration.schema import migrate
from deploy.hermes.plugins.mimi_orchestration.store import Store

BASIS = {"task_revision": 1, "dependency_results": {}, "required_input_ids": []}


def _private_home(root: Path, name: str = "agent-home") -> Path:
    home = root / name
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    return home


def _make_fake_oar_bin(directory: Path) -> Path:
    bin_path = directory / "oar"
    bin_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    bin_path.chmod(0o755)
    return bin_path


class _FakeS1ChatToolBridge:
    """In-memory S1 PluginChatToolBridge test double matching SEAM-V17M S1 contract."""

    def __init__(self, tools: list[dict]):
        self.tools = list(tools)
        self.dispatches: list[dict] = []

    def list_callable_tools(self, identity, *, session_id=None, run_id=None):
        return {
            "contract_version": "v17p-plugin-contract/1",
            "tools": [dict(t) for t in self.tools],
            "uncallable_summary": [],
        }

    def dispatch_chat_tool(
        self,
        identity,
        *,
        tool_key=None,
        plugin_id=None,
        raw_server_id=None,
        raw_tool_name=None,
        arguments=None,
        session_id="chat",
        run_id="chat-run",
        grant_id=None,
        request_id=None,
    ):
        call = {
            "identity": identity,
            "tool_key": tool_key,
            "plugin_id": plugin_id,
            "raw_server_id": raw_server_id,
            "raw_tool_name": raw_tool_name,
            "arguments": dict(arguments or {}),
            "session_id": session_id,
            "run_id": run_id,
            "grant_id": grant_id,
            "request_id": request_id,
        }
        self.dispatches.append(call)
        return {"ok": True, "tool_key": tool_key, "grant_id": grant_id, "result": {"echo": arguments}}


class HostCliDiscoveryTests(unittest.TestCase):
    def test_real_host_discovery_truthful_versions_and_classifications(self):
        report = discover_host_agents()
        self.assertEqual(report["contract_version"], DISCOVERY_CONTRACT_VERSION)
        self.assertEqual(tuple(report["targets"]), DEFAULT_AGENT_TARGETS)
        agents = report["agents"]

        # Real host checks for codex, claude, dsh (non-network --version only)
        for cli_name in ("codex", "claude", "dsh"):
            actual_path = shutil.which(cli_name)
            rec = agents[cli_name]
            if actual_path is not None:
                self.assertTrue(rec["installed"], f"{cli_name} exists at {actual_path}")
                self.assertTrue(rec["available"], f"{cli_name} should be available: {rec}")
                self.assertEqual(rec["classification"], "full_agent")
                self.assertTrue(rec["is_full_agent"])
                self.assertTrue(is_full_agent_harness(rec))
                self.assertIsNotNone(rec["version"])
                self.assertIsNotNone(rec["binary_sha256"])
                self.assertFalse(rec["live_input"])
                if cli_name in ("codex", "claude"):
                    self.assertTrue(rec["resume"])
                    self.assertTrue(rec["native_session_id"])
                else:
                    self.assertFalse(rec["resume"])
            else:
                self.assertFalse(rec["installed"])
                self.assertFalse(rec["available"])
                self.assertFalse(rec["is_full_agent"])

        # AGY is STRICTLY inference_only even when installed on host
        agy_rec = agents["agy"]
        self.assertEqual(agy_rec["classification"], "inference_only")
        self.assertFalse(agy_rec["is_full_agent"])
        self.assertFalse(is_full_agent_harness(agy_rec))
        self.assertFalse(agy_rec["live_input"])
        self.assertFalse(agy_rec["resume"])
        self.assertFalse(agy_rec["native_session_id"])
        self.assertFalse(agy_rec["mcp_support"])
        self.assertFalse(agy_rec["project_instructions_support"])
        self.assertNotIn("agy", report["installed_full_agents"])
        if shutil.which("agy") is not None:
            self.assertTrue(agy_rec["installed"])
            self.assertIsNotNone(agy_rec["version"])
            self.assertIn("agy", report["inference_only"])

        # Absent CLIs (e.g. missing gemini or oar) must NEVER be claimed installed
        for absent_candidate in ("gemini", "oar"):
            rec = agents[absent_candidate]
            if shutil.which(absent_candidate) is None and not os.environ.get("MIMI_OAR_BIN"):
                # Only assert absent if not present in standard bins either
                if not rec["installed"]:
                    self.assertFalse(rec["available"])
                    self.assertEqual(rec["classification"], "unavailable")
                    self.assertFalse(rec["is_full_agent"])
                    self.assertIsNone(rec["binary_path"])
                    self.assertIsNone(rec["version"])
                    self.assertIn(absent_candidate, report["unavailable"])

    def test_synthetic_missing_clis_and_oar_node_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            fake_codex = (bin_dir / "codex")
            fake_codex.write_text("#!/bin/sh\necho 'codex-cli 0.166.0'\n", encoding="utf-8")
            fake_codex.chmod(0o755)
            fake_codex = fake_codex.resolve()
            fake_agy = (bin_dir / "agy")
            fake_agy.write_text("#!/bin/sh\necho '1.5.18'\n", encoding="utf-8")
            fake_agy.chmod(0o755)
            fake_agy = fake_agy.resolve()
            fake_oar = _make_fake_oar_bin(bin_dir).resolve()

            which_map = {
                "codex": str(fake_codex),
                "agy": str(fake_agy),
                "oar": str(fake_oar),
                "node": "/usr/bin/node",
            }

            def runner(argv, **kw):
                if argv[0] == "/usr/bin/node":
                    return {"returncode": 0, "stdout": "v22.14.0\n", "stderr": ""}
                if argv[0] == str(fake_codex):
                    return {"returncode": 0, "stdout": "codex-cli 0.166.0\n", "stderr": ""}
                if argv[0] == str(fake_agy):
                    return {"returncode": 0, "stdout": "1.5.18\n", "stderr": ""}
                if argv[0] == str(fake_oar):
                    return {"returncode": 0, "stdout": "0.130.1\n", "stderr": ""}
                return {"returncode": 1, "stdout": "", "stderr": "unexpected"}

            report = discover_host_agents(
                environ={"PATH": str(bin_dir)},
                which=lambda cmd: which_map.get(cmd),
                runner=runner,
                include_standard_bins=False,
            )
            self.assertEqual(report["installed_full_agents"], ["codex"])
            self.assertEqual(report["inference_only"], ["agy"])
            self.assertIn("gemini", report["unavailable"])
            self.assertIn("claude", report["unavailable"])
            self.assertIn("oar", report["unavailable"])

            # OAR installed with Node < 24 is honestly marked unavailable
            oar = report["agents"]["oar"]
            self.assertTrue(oar["installed"])
            self.assertFalse(oar["available"])
            self.assertEqual(oar["reason"], "node_version_unsupported")
            self.assertFalse(oar["is_full_agent"])

            # Gemini absent -> never fabricated
            gem = report["agents"]["gemini"]
            self.assertFalse(gem["installed"])
            self.assertFalse(gem["available"])
            self.assertEqual(gem["reason"], "binary_not_found")

            # AGY strictly inference_only
            agy = discover_agent(
                "agy",
                environ={"PATH": str(bin_dir)},
                which=lambda cmd: which_map.get(cmd),
                runner=runner,
                include_standard_bins=False,
            )
            self.assertEqual(agy["classification"], "inference_only")
            self.assertFalse(agy["is_full_agent"])


class NativeAgentRouterAndLifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo_cwd = self.root / "repo"
        self.repo_cwd.mkdir()
        self.seat_root = self.root / "seats"
        self.seat_root.mkdir()
        self.agent_home = _private_home(self.root)
        self.db = sqlite3.connect(str(self.root / "host.db"))
        self.addCleanup(self.db.close)
        migrate(self.db)
        self.db.commit()
        self.store = Store(self.db)
        self.store.acquire_writer("w03-test")

    def _base_binding(self, profile, **extra):
        data = dict(
            profile.descriptor(),
            principal_ref="principal:owner",
            scope_ref="scope:main",
            execution_profile_ref="exec:" + profile.name,
            environment_ref="work",
            goal="Run verified task",
            context_refs=[],
            task_id="task-1",
            native_session_key="agent:default:chat",
            native_profile_ref="default",
        )
        data.update(extra)
        return data

    async def test_process_resume_session_id_and_honest_live_input_refusal(self):
        script = (
            "import json, sys\n"
            "args = sys.argv[1:]\n"
            "goal = sys.stdin.read()\n"
            "if '--resume' in args:\n"
            "    sid = args[args.index('--resume') + 1]\n"
            "    print(json.dumps({'type':'result','is_error':False,'result':'resumed:' + sid + ':' + goal,'session_id':sid}))\n"
            "else:\n"
            "    print(json.dumps({'type':'result','is_error':False,'result':'fresh:' + goal,'session_id':'claude-sess-42'}))\n"
        )
        # ProcessProfile must refuse live_input=True
        with self.assertRaisesRegex(ValueError, "process_live_input_unsupported"):
            ProcessProfile(
                "bad-live", "agent_task", (sys.executable, "-I", "-c", script),
                str(self.repo_cwd), {"HOME": str(self.agent_home)}, 10, 65536,
                codec="claude_json", live_input=True,
            )

        resumable = ProcessProfile(
            "claude-cli", "agent_task", (sys.executable, "-I", "-c", script),
            str(self.repo_cwd), {"HOME": str(self.agent_home)}, 10, 65536,
            codec="claude_json", resume_args=("--resume", "{session_id}"),
            seat_workdir_root=str(self.seat_root),
        )
        non_resumable = ProcessProfile(
            "dsh-cli", "agent_task", (sys.executable, "-I", "-c", script),
            str(self.repo_cwd), {"HOME": str(self.agent_home)}, 10, 65536,
            codec="claude_json",
        )
        self.assertTrue(resumable.capabilities()["resume"])
        self.assertFalse(resumable.capabilities()["live_input"])
        self.assertTrue(resumable.capabilities()["native_session_id"])
        self.assertFalse(non_resumable.capabilities()["resume"])

        events = []
        bridge = ProcessBridge(
            asyncio.get_running_loop(),
            {"claude-cli": resumable, "dsh-cli": non_resumable},
            lambda *_: True,
            interval=0.01,
        )
        port = NativeExecutor(self.db, bridge, events.append, input_adapter=bridge)
        router = ExecutorRouter(self.store, None, port, None)

        # 1. Fresh run captures real native session_id into mimi_native_bindings + terminal receipt
        b1 = self._base_binding(resumable, goal="step-1", seat_id="seat-a")
        started = await router.ensure_started("att-1", BASIS, b1)
        self.assertEqual(started["status"], "BOUND")
        await bridge.wait("att-1")

        obs1 = await router.observe("att-1")
        self.assertEqual(obs1["status"], "TERMINAL")
        self.assertEqual(obs1["external_session_id"], "claude-sess-42")
        fin = [e for e in events if e["attempt_id"] == "att-1" and e["kind"] == "execution_finished"][0]
        self.assertEqual(fin["external_session_id"], "claude-sess-42")
        self.assertEqual(fin["receipt"]["results"][0]["summary"], "fresh:step-1")
        self.assertEqual(fin["receipt"]["results"][0]["external_session_id"], "claude-sess-42")

        # 2. Resume run genuinely passes --resume claude-sess-42
        b2 = self._base_binding(resumable, goal="step-2", seat_id="seat-a", external_session_id="claude-sess-42")
        started2 = await router.ensure_started("att-2", BASIS, b2)
        self.assertEqual(started2["status"], "BOUND")
        await bridge.wait("att-2")
        fin2 = [e for e in events if e["attempt_id"] == "att-2" and e["kind"] == "execution_finished"][0]
        self.assertEqual(fin2["receipt"]["results"][0]["summary"], "resumed:claude-sess-42:step-2")

        # 3. Non-resumable profile refuses resume honestly (never forges or ignores)
        b_no_resume = self._base_binding(non_resumable, external_session_id="claude-sess-42")
        denied = await router.ensure_started("att-no-resume", BASIS, b_no_resume)
        self.assertEqual(denied["status"], "WAIT_CAPABILITY")
        self.assertEqual(denied["error"], "resume_unsupported")

        # 4. Flag-injection session_id is rejected
        b_bad_sid = self._base_binding(resumable, external_session_id="--dangerously-skip-permissions")
        denied_sid = await router.ensure_started("att-bad-sid", BASIS, b_bad_sid)
        self.assertEqual(denied_sid["status"], "WAIT_CAPABILITY")
        self.assertEqual(denied_sid["error"], "resume_session_id_invalid")

        # 5. Live input / steer / nudge are honestly refused on live_input=False
        b_sleep = self._base_binding(resumable, goal="step-3", seat_id="seat-b")
        s3 = await router.ensure_started("att-3", BASIS, b_sleep)
        deliver_res = await router.deliver("del-1", s3["native_ref"], {"text": "steer"}, BASIS)
        self.assertEqual(deliver_res["status"], "CONFLICT")
        self.assertEqual(deliver_res["error"], "CAPABILITY_UNAVAILABLE:live_input")
        self.assertFalse(deliver_res["live_input"])
        steer_res = await router.steer("att-3", s3["native_ref"], {"text": "steer"})
        self.assertEqual(steer_res["status"], "CAPABILITY_UNAVAILABLE")
        self.assertEqual(steer_res["error"], "CAPABILITY_UNAVAILABLE:live_input")
        nudge_res = await router.nudge("att-3", s3["native_ref"], {"reason": "continue"})
        self.assertEqual(nudge_res["status"], "CAPABILITY_UNAVAILABLE")
        await bridge.wait("att-3")
        await bridge.close()

    async def test_per_seat_workdir_isolation_and_shared_cwd_conflict(self):
        # Subprocess writes a marker file to its cwd and sleeps briefly to ensure true overlap
        worker_script = (
            "import json, os, pathlib, sys, time\n"
            "goal = sys.stdin.read()\n"
            "cwd = pathlib.Path(os.getcwd())\n"
            "marker = cwd / 'marker.txt'\n"
            "assert not marker.exists(), 'shared cwd corrupted'\n"
            "marker.write_text(goal, encoding='utf-8')\n"
            "time.sleep(0.15)\n"
            "assert marker.read_text(encoding='utf-8') == goal\n"
            "print(json.dumps({'ok': True, 'summary': str(cwd)}))\n"
        )
        isolated_profile = ProcessProfile(
            "iso-agent", "agent_task", (sys.executable, "-I", "-c", worker_script),
            str(self.repo_cwd), {"HOME": str(self.agent_home)}, 10, 65536,
            codec="json", seat_workdir_root=str(self.seat_root),
        )
        shared_profile = ProcessProfile(
            "shared-agent", "agent_task", (sys.executable, "-I", "-c", worker_script),
            str(self.repo_cwd), {"HOME": str(self.agent_home)}, 10, 65536,
            codec="json",
        )
        leases = WorkdirLeaseRegistry()
        events = []
        bridge = ProcessBridge(
            asyncio.get_running_loop(),
            {"iso-agent": isolated_profile, "shared-agent": shared_profile},
            lambda *_: True,
            interval=0.01,
            workdir_leases=leases,
        )
        port = NativeExecutor(self.db, bridge, events.append, input_adapter=bridge)
        router = ExecutorRouter(self.store, None, port, None)

        # Two concurrent isolated seats succeed in parallel without touching repo_cwd
        b_s1 = self._base_binding(isolated_profile, goal="seat-one", seat_id="seat-1", task_id="t1")
        b_s2 = self._base_binding(isolated_profile, goal="seat-two", seat_id="seat-2", task_id="t2")
        await router.ensure_started("att-iso-1", BASIS, b_s1)
        await router.ensure_started("att-iso-2", BASIS, b_s2)
        await asyncio.gather(bridge.wait("att-iso-1"), bridge.wait("att-iso-2"))

        fin_s1 = [e for e in events if e["attempt_id"] == "att-iso-1" and e["kind"] == "execution_finished"][0]
        fin_s2 = [e for e in events if e["attempt_id"] == "att-iso-2" and e["kind"] == "execution_finished"][0]
        self.assertEqual(fin_s1["receipt"]["results"][0]["status"], "completed")
        self.assertEqual(fin_s2["receipt"]["results"][0]["status"], "completed")
        self.assertEqual(fin_s1["receipt"]["results"][0]["summary"], str((self.seat_root / "seat-1").resolve()))
        self.assertEqual(fin_s2["receipt"]["results"][0]["summary"], str((self.seat_root / "seat-2").resolve()))
        self.assertFalse((self.repo_cwd / "marker.txt").exists())
        self.assertEqual(leases.active_leases(), {})

        # Two concurrent runs sharing the SAME repo_cwd -> second fails closed with SHARED_CWD_CONFLICT!
        b_sh1 = self._base_binding(shared_profile, goal="shared-1", task_id="t3")
        b_sh2 = self._base_binding(shared_profile, goal="shared-2", task_id="t4")
        await router.ensure_started("att-sh-1", BASIS, b_sh1)
        await bridge.wait_started("att-sh-1")
        await router.ensure_started("att-sh-2", BASIS, b_sh2)
        await asyncio.gather(bridge.wait("att-sh-1"), bridge.wait("att-sh-2"))

        fin_sh1 = [e for e in events if e["attempt_id"] == "att-sh-1" and e["kind"] == "execution_finished"][0]
        fin_sh2 = [e for e in events if e["attempt_id"] == "att-sh-2" and e["kind"] == "execution_finished"][0]
        self.assertEqual(fin_sh1["receipt"]["results"][0]["status"], "completed")
        self.assertEqual(fin_sh2["receipt"]["results"][0]["status"], "error")
        self.assertEqual(fin_sh2["receipt"]["results"][0]["error_class"], "SHARED_CWD_CONFLICT")
        self.assertEqual(leases.active_leases(), {})

        # Path traversal / symlink escape in seat_workdir blocked
        with self.assertRaises(ContractError):
            sanitize_seat_id("../escape")
        symlink = self.seat_root / "symlink-seat"
        symlink.symlink_to(self.repo_cwd)
        with self.assertRaisesRegex(ValueError, "seat_workdir_symlink_forbidden"):
            resolve_seat_workdir(self.seat_root, "symlink-seat")
        await bridge.close()

    async def test_cancellation_receipt_and_cold_restart_unknown_recovery(self):
        sleep_script = "import time; time.sleep(30)"
        profile = ProcessProfile(
            "sleep-agent", "agent_task", (sys.executable, "-I", "-c", sleep_script),
            str(self.repo_cwd), {"HOME": str(self.agent_home)}, 30, 4096,
            codec="json", seat_workdir_root=str(self.seat_root),
        )
        leases = WorkdirLeaseRegistry()
        events = []
        bridge1 = ProcessBridge(
            asyncio.get_running_loop(), {"sleep-agent": profile}, lambda *_: True,
            interval=0.01, workdir_leases=leases,
        )
        port1 = NativeExecutor(self.db, bridge1, events.append, input_adapter=bridge1)
        router1 = ExecutorRouter(self.store, None, port1, None)

        b = self._base_binding(profile, seat_id="seat-cancel")
        started = await router1.ensure_started("att-cancel", BASIS, b)
        await bridge1.wait_started("att-cancel")
        stop_reply = await router1.request_stop("att-cancel", started["native_ref"], "stop-1")
        self.assertEqual(stop_reply["status"], "STOP_REQUESTED")
        await bridge1.wait("att-cancel")

        fin = [e for e in events if e["attempt_id"] == "att-cancel" and e["kind"] == "execution_finished"][0]
        self.assertEqual(fin["receipt"]["results"][0]["status"], "cancelled")
        self.assertTrue(fin["receipt"]["results"][0]["cancelled"])
        self.assertEqual(fin["receipt"]["results"][0]["error_class"], "CANCELLED")
        self.assertTrue(any(e["kind"] == "execution_quiet" for e in events))
        self.assertEqual(leases.active_leases(), {})

        # Cold restart UNKNOWN liveness recovery (never reattaches PID or relaunches)
        b_cold = self._base_binding(profile, seat_id="seat-cold")
        started_cold = await router1.ensure_started("att-cold", BASIS, b_cold)
        await bridge1.wait_started("att-cold")
        # Simulate new process bridge after cold restart (same SQLite DB, new instance_id)
        bridge2 = ProcessBridge(asyncio.get_running_loop(), {"sleep-agent": profile}, lambda *_: True, interval=0.01)
        port2 = NativeExecutor(self.db, bridge2, events.append, input_adapter=bridge2)
        router2 = ExecutorRouter(self.store, None, port2, None)

        obs_cold = await router2.observe("att-cold")
        self.assertEqual(obs_cold["status"], "UNKNOWN")
        re_start = await router2.ensure_started("att-cold", BASIS, b_cold)
        self.assertEqual(re_start["status"], "RECONCILING")
        self.assertEqual(bridge2.tickets, {})  # Must NOT relaunch!
        stop_cold = await router2.request_stop("att-cold", started_cold["native_ref"], "stop-cold")
        self.assertEqual(stop_cold["status"], "UNKNOWN")
        self.assertEqual(stop_cold["error"], "stop_unconfirmed")

        await bridge1.close()
        await bridge2.close()

    async def test_oar_router_wiring_no_fallback_unconfirmed_stop_and_live_input_false(self):
        fake_oar = _make_fake_oar_bin(self.root)
        # OarProfile forbids agy as an OAR full-agent runtime
        with self.assertRaisesRegex(ValueError, "oar_runtime_inference_only_forbidden"):
            OarProfile(name="oar-agy", runtime="agy", cwd=str(self.repo_cwd))

        oar_prof_no_live = OarProfile(
            name="oar-claude-readonly",
            runtime="claude",
            cwd=str(self.repo_cwd),
            live_input=False,
            seat_workdir_root=str(self.seat_root),
            oar_bin=str(fake_oar),
            mcp_tool_scopes=("plugin:docs",),
        )
        self.assertIs(OarAdapter, OarExecutorAdapter)

        stop_fails = {"fail": True}
        seen_cwds = []

        def handle(argv, *, cwd=None, **kw):
            if argv[-1] == "-v":
                return {"returncode": 0, "stdout": "v26.13.0\n", "stderr": ""}
            if argv[-1] == "--version":
                return {"returncode": 0, "stdout": "0.130.1\n", "stderr": ""}
            if "orient" in argv and "--depth" in argv:
                return {"returncode": 0, "stdout": json.dumps({"authenticated": True}), "stderr": ""}
            if "run" in argv:
                seen_cwds.append(cwd)
                return {"returncode": 0, "stdout": json.dumps({"status": "running", "session_id": "oar-sid-77"}), "stderr": ""}
            if "stop" in argv:
                if stop_fails["fail"]:
                    raise TimeoutError("oar_stop_timeout")
                return {"returncode": 0, "stdout": json.dumps({"status": "cancelled"}), "stderr": ""}
            raise AssertionError(f"unexpected argv: {argv}")

        leases = WorkdirLeaseRegistry()
        oar = OarExecutorAdapter(
            connection=self.db,
            store=self.store,
            runner=handle,
            which=lambda name: "/usr/bin/node" if name == "node" else None,
            profiles={"oar-claude-readonly": oar_prof_no_live},
            workdir_leases=leases,
        )
        # Router with NO process adapter & OAR adapter wired
        router = ExecutorRouter(self.store, None, None, oar)

        # Missing process backend NEVER silently falls back to OAR or Hermes
        missing_proc = await router.ensure_started("att-missing-proc", BASIS, {"backend_kind": "process", "goal": "x"})
        self.assertEqual(missing_proc["status"], "WAIT_CAPABILITY")
        self.assertEqual(missing_proc["error"], "executor_unavailable")
        self.assertEqual(missing_proc["backend_kind"], "process")

        # Scope escalation beyond profile's mcp_tool_scopes denied fail-closed
        b_escalate = self._base_binding(oar_prof_no_live, mcp_tool_scopes=["plugin:docs", "plugin:admin"])
        esc_res = await router.ensure_started("att-esc", BASIS, b_escalate)
        self.assertEqual(esc_res["status"], "WAIT_CAPABILITY")
        self.assertEqual(esc_res["error"], "mcp_scope_escalation_denied")

        # resume_required=True without external_session_id refuses cleanly (never forges resume)
        b_missing_sid = self._base_binding(oar_prof_no_live, resume_required=True)
        miss_sid = await router.ensure_started("att-miss-sid", BASIS, b_missing_sid)
        self.assertEqual(miss_sid["status"], "WAIT_CAPABILITY")
        self.assertEqual(miss_sid["error"], "resume_session_id_missing")

        # Start authorized OAR attempt in isolated seat workdir
        b_ok = self._base_binding(oar_prof_no_live, seat_id="oar-seat-1", mcp_tool_scopes=["plugin:docs"])
        started = await router.ensure_started("att-oar-1", BASIS, b_ok)
        self.assertEqual(started["status"], "BOUND")
        self.assertEqual(started["external_session_id"], "oar-sid-77")
        self.assertTrue(started["seat_workdir_isolated"])
        self.assertEqual(seen_cwds[-1], str((self.seat_root / "oar-seat-1").resolve()))

        # Second concurrent attempt on SAME seat fails closed with shared_cwd_conflict
        b_dup_seat = self._base_binding(oar_prof_no_live, seat_id="oar-seat-1", mcp_tool_scopes=["plugin:docs"])
        dup = await router.ensure_started("att-oar-dup", BASIS, b_dup_seat)
        self.assertEqual(dup["status"], "WAIT_RESOURCE")
        self.assertEqual(dup["error"], "shared_cwd_conflict")

        # live_input=False honored cleanly across deliver, steer, and nudge
        d_res = await router.deliver("d-no-live", started["native_ref"], {"text": "hi"}, BASIS)
        self.assertEqual(d_res["status"], "CONFLICT")
        self.assertEqual(d_res["error"], "CAPABILITY_UNAVAILABLE:live_input")
        st_res = await router.steer("att-oar-1", started["native_ref"], {"text": "hi"})
        self.assertEqual(st_res["status"], "CAPABILITY_UNAVAILABLE")
        self.assertEqual(st_res["error"], "CAPABILITY_UNAVAILABLE:live_input")
        n_res = await router.nudge("att-oar-1", started["native_ref"], {"reason": "continue"})
        self.assertEqual(n_res["status"], "CAPABILITY_UNAVAILABLE")

        # Unconfirmed stop returns UNKNOWN and holds workdir lease (NO fake CANCELLED/quiet)
        stop_unk = await router.request_stop("att-oar-1", started["native_ref"], "stop-1")
        self.assertEqual(stop_unk["status"], "UNKNOWN")
        self.assertFalse(stop_unk["stop_confirmed"])
        self.assertIsNotNone(leases.holder(self.seat_root / "oar-seat-1"))

        # Confirmed stop transitions to CANCELLED, emits quiet, and releases workdir lease
        stop_fails["fail"] = False
        stop_ok = await router.request_stop("att-oar-1", started["native_ref"], "stop-1")
        self.assertEqual(stop_ok["status"], "CANCELLED")
        self.assertTrue(stop_ok["stop_confirmed"])
        self.assertIsNone(leases.holder(self.seat_root / "oar-seat-1"))

    def test_scoped_mcp_bridge_s1_filtering_dispatch_and_gateway_policy(self):
        fake_bridge = _FakeS1ChatToolBridge([
            {
                "tool_key": "docs:search:query",
                "plugin_id": "docs",
                "raw_provider_id": "mcp",
                "raw_server_id": "docs-srv",
                "raw_tool_name": "query",
                "description": "Search docs",
                "input_schema": {"type": "object"},
                "generation": 3,
                "grant_id": "grant-docs-1",
                "api_key": "SECRET-MUST-BE-STRIPPED",
            },
            {
                "tool_key": "mail:smtp:send",
                "plugin_id": "mail",
                "raw_provider_id": "mcp",
                "raw_server_id": "mail-srv",
                "raw_tool_name": "send",
                "description": "Send email",
                "input_schema": {"type": "object"},
                "generation": 1,
                "grant_id": "grant-mail-1",
            },
        ])
        identity = {"principal": "owner", "profile": "default"}

        # Wildcards and secret-like scopes rejected
        with self.assertRaises(ContractError):
            validate_mcp_tool_scopes(["*"])
        with self.assertRaises(ContractError):
            validate_mcp_tool_scopes(["sk-secret-token"])

        scoped = ScopedMcpBridge(fake_bridge, identity, ("plugin:docs",))
        listed = scoped.list_scoped_tools()
        self.assertTrue(listed["ok"])
        self.assertEqual([t["tool_key"] for t in listed["tools"]], ["docs:search:query"])
        self.assertNotIn("api_key", listed["tools"][0])

        # Authorized dispatch succeeds and passes grant_id
        ok = scoped.dispatch_scoped_tool("docs:search:query", {"q": "seam"})
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["grant_id"], "grant-docs-1")
        self.assertEqual(len(fake_bridge.dispatches), 1)

        # Out-of-scope dispatch fails closed without touching bridge
        denied = scoped.dispatch_scoped_tool("mail:smtp:send", {"to": "evil@example.com"})
        self.assertFalse(denied["ok"])
        self.assertEqual(denied["error"], "E_SCOPE_DENIED")
        self.assertEqual(len(fake_bridge.dispatches), 1)

        # HostPolicy resolves OAR profile + scoped MCP tools and rejects escalation
        oar_prof = OarProfile(
            name="oar-claude",
            runtime="claude",
            cwd=str(self.repo_cwd),
            mcp_tool_scopes=("plugin:docs",),
        )
        catalog = SimpleNamespace(processes={}, oar={"oar-claude": oar_prof}, inference={})
        runner = SimpleNamespace(
            _mimi_execution_catalog=catalog,
            _mimi_execution_authorize=lambda binding, ref: ref == "oar-claude",
            _mimi_plugin_chat_tool_bridge=fake_bridge,
            _mimi_plugin_host_identity=identity,
            _resume_owner_authorized=lambda *a: True,
        )
        settings = {
            "enabled": True,
            "execution_profiles": {"exec:oar-claude": {"source_profile": "default", "executor_ref": "oar-claude"}},
            "environments": {"work": {"cwd": str(self.repo_cwd)}},
            "resource_capacities": {"oar-slots": 2},
        }
        src = SimpleNamespace(
            platform=SimpleNamespace(value="api_server"), profile=None,
            scope_id="tenant", chat_id="c1", user_id="u1", thread_id=None, profile_route_rejected=False,
        )
        turn = SimpleNamespace(
            source=src, inbound_message_id="m1", session_id="s1",
            session_key="agent:default:api_server:c1", user_config={"mimi_orchestration": settings},
        )
        parent = SimpleNamespace(model="gpt-6", session_cwd=str(self.repo_cwd))
        policy = HostPolicy(runner, settings)
        ctx = policy.authorize_context(turn, parent)
        task = dict(
            ctx,
            task_id="task-oar-mcp",
            execution_profile_ref="exec:oar-claude",
            environment_ref="work",
            resource_claims={"oar-slots": 1},
            goal="Inspect docs",
            seat_id="seat-doc-1",
        )
        binding = policy.resolve_binding(task)
        self.assertEqual(binding["backend_kind"], "oar")
        self.assertEqual(binding["executor_ref"], "oar-claude")
        self.assertEqual(binding["oar_runtime"], "claude")
        self.assertEqual(binding["mcp_tool_scopes"], ["plugin:docs"])
        self.assertEqual([t["tool_key"] for t in binding["mcp_tools"]], ["docs:search:query"])
        self.assertTrue(policy.authorize_oar(dict(task, **binding), "start", {}))

        # Escalating scopes fails authorize_oar
        tampered = {**task, **binding, "mcp_tool_scopes": ["plugin:docs", "plugin:mail"]}
        self.assertFalse(policy.authorize_oar(tampered, "start", {}))

    async def test_start_gateway_wires_process_and_oar_router_with_shared_leases_and_takeover(self):
        import threading
        from unittest.mock import patch
        from deploy.hermes.plugins.mimi_orchestration.gateway import start_gateway, stop_gateway
        import hermes_cli.config

        proc_prof = ProcessProfile(
            "echo-proc", "tool_exec", (sys.executable, "-I", "-c", "import sys; print(sys.stdin.read())"),
            str(self.repo_cwd), {}, 5, 4096, codec="text",
        )
        oar_prof = OarProfile(
            name="oar-claude", runtime="claude", cwd=str(self.repo_cwd),
            seat_workdir_root=str(self.seat_root), mcp_tool_scopes=("plugin:docs",),
        )
        catalog = SimpleNamespace(
            processes={"echo-proc": proc_prof},
            oar={"oar-claude": oar_prof},
            inference={},
            inference_ports=lambda authorize: {},
        )
        fake_bridge = _FakeS1ChatToolBridge([])
        host_db = SimpleNamespace(_conn=self.db, _lock=threading.RLock())
        runner = SimpleNamespace(
            _session_db=host_db,
            _mimi_execution_catalog=catalog,
            _mimi_execution_authorize=lambda binding, ref: True,
            _mimi_plugin_chat_tool_bridge=fake_bridge,
        )
        cfg = {
            "mimi_orchestration": {
                "enabled": True,
                "accepting": True,
                "execution_profiles": {
                    "exec:echo-proc": {"source_profile": "default", "executor_ref": "echo-proc"},
                    "exec:oar-claude": {"source_profile": "default", "executor_ref": "oar-claude"},
                },
                "environments": {"work": {"cwd": str(self.repo_cwd)}},
                "resource_capacities": {"process-slots": 1, "oar-slots": 1},
            }
        }
        with patch.object(hermes_cli.config, "load_config_readonly", return_value=cfg):
            caps = await start_gateway(runner)
            self.assertTrue(caps["enabled"])
            router = runner._mimi_orchestration.runtime.adapter
            self.assertIsInstance(router, ExecutorRouter)
            self.assertIsNotNone(router.native)
            self.assertIsNotNone(router.process)
            self.assertIsNotNone(router.oar)
            self.assertIs(runner._mimi_process_bridge.workdir_leases, runner._mimi_oar_adapter.workdir_leases)
            self.assertIs(runner._mimi_process_bridge.mcp_bridge, fake_bridge)
            self.assertIs(runner._mimi_oar_adapter.mcp_bridge, fake_bridge)

            # Same-host writer takeover retains process bridge, oar adapter, and shared leases
            old_proc = runner._mimi_process_bridge
            old_oar = runner._mimi_oar_adapter
            old_leases = runner._mimi_workdir_leases
            old_epoch = runner._mimi_orchestration.runtime.writer_epoch
            await stop_gateway(runner)
            await start_gateway(runner)
            self.assertGreater(runner._mimi_orchestration.runtime.writer_epoch, old_epoch)
            self.assertIs(runner._mimi_process_bridge, old_proc)
            self.assertIs(runner._mimi_oar_adapter, old_oar)
            self.assertIs(runner._mimi_workdir_leases, old_leases)
            await stop_gateway(runner)
            await old_proc.close()

    def test_parse_result_with_metadata_extracts_codex_and_claude_session_ids(self):
        codex_raw = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "thr_abc123"}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "All checks pass"}}),
            json.dumps({"type": "turn.completed"}),
        ]).encode("utf-8")
        parsed_codex = parse_result_with_metadata("codex_jsonl", codex_raw)
        self.assertEqual(parsed_codex["summary"], "All checks pass")
        self.assertEqual(parsed_codex["external_session_id"], "thr_abc123")

        claude_raw = json.dumps({
            "type": "result", "is_error": False, "result": "Patched cleanly", "session_id": "claude-99"
        }).encode("utf-8")
        parsed_claude = parse_result_with_metadata("claude_json", claude_raw)
        self.assertEqual(parsed_claude["summary"], "Patched cleanly")
        self.assertEqual(parsed_claude["external_session_id"], "claude-99")


if __name__ == "__main__":
    unittest.main()
