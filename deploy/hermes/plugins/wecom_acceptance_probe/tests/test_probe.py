"""Offline probe tests: real snapshot queue/resolver; fake existing adapter, no I/O.

Only this suite runs. HERMES_PROBE_REFERENCE may select the read-only host snapshot.
"""
import asyncio
import contextvars
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

REFERENCE = Path(os.environ.get(
    "HERMES_PROBE_REFERENCE",
    "~/Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017",
)).expanduser()
sys.path.insert(0, str(REFERENCE))
from tools import approval
from tools.approval_gateway_wait import _ApprovalEntry
from gateway.config import Platform
from gateway.platforms.base import ExecApprovalPrompt, SendResult
from agent.secret_scope import reset_secret_scope, set_secret_scope
import hermes_constants

SOURCE = Path(__file__).resolve().parents[1] / "__init__.py"
spec = importlib.util.spec_from_file_location("acceptance_probe_under_test", SOURCE)
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)
SCOPE = contextvars.ContextVar("probe_test_scope", default="wrong-profile")


class Context:
    profile_name = "default"

    def __init__(self, profile="default"):
        self.profile_name = profile
        self.cleanups = []

    def on_unload(self, callback):
        self.cleanups.append(callback)

    def spawn_task(self, coro, *, name=None):
        return asyncio.create_task(coro, name=name)


class Adapter:
    _WECOM_TEMPLATE_CARDS = True
    is_connected = True

    def __init__(self):
        self._wecom_approval_cards = {"ordinary-token": {
            "session_key": "ordinary", "request_id": "ordinary-request"}}
        self._wecom_card_claims = {("ordinary", "owner", "ordinary-token"): 1}
        self.sent = []
        self.mode = "once"
        self.started = asyncio.Event()

    async def _send_exec_approval_prompt(self, prompt):
        assert isinstance(prompt, ExecApprovalPrompt)
        assert SCOPE.get() == "default"
        assert prompt.chat_id == "configured-owner-for-test"
        assert prompt.session_key.startswith("wecom-acceptance:")
        rid = prompt.metadata["_wecom_approval_request_id"]
        assert any(e.data["request_id"] == rid
                   for e in approval._gateway_queues[prompt.session_key])
        self.sent.append(prompt)
        self.started.set()
        self._wecom_approval_cards["synthetic-token"] = {
            "session_key": prompt.session_key, "request_id": rid}
        self._wecom_card_claims[(prompt.chat_id, prompt.chat_id, "synthetic-token")] = 1
        if self.mode == "raise":
            raise RuntimeError("SECRET exception must never be serialized")
        if self.mode == "hang":
            await asyncio.Event().wait()
        if self.mode == "fail_resolved":
            approval.resolve_gateway_approval(prompt.session_key, "once", request_id=rid)
        if self.mode in ("fail", "fail_resolved"):
            return SendResult(success=False, error="SECRET remote error")
        if self.mode in ("once", "deny", "session", "always"):
            assert approval.resolve_gateway_approval(
                prompt.session_key, "once", request_id="wrong-request") == 0
            assert approval.resolve_gateway_approval(
                prompt.session_key, self.mode, request_id=rid) == 1
        elif self.mode == "event_only":
            approval._gateway_queues[prompt.session_key][0].event.set()
        elif self.mode == "forged_result":
            entry = approval._gateway_queues[prompt.session_key][0]
            entry.result = "once"
            entry.event.set()  # Not resolved/removed by the real resolver.
        return SendResult(success=True, message_id="synthetic-token")


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.marker = self.home / probe.MARKER_NAME
        self.result = self.home / probe.RESULT_NAME
        self.adapter = Adapter()
        self.ctx = Context()
        self.selected = []
        self.runner = types.SimpleNamespace(
            _gateway_loop=asyncio.get_running_loop(), _primary_profile_name="default",
            _served_profile_homes={"default": self.home},
            _authorization_adapter=self.select_adapter)

        @contextmanager
        def scope(home, secrets):
            self.assertEqual(home, self.home)
            token = SCOPE.set("default")
            secret_token = set_secret_scope(secrets)
            try:
                yield
            finally:
                reset_secret_scope(secret_token)
                SCOPE.reset(token)

        self.gateway = types.SimpleNamespace(
            _gateway_runner_ref=lambda: self.runner,
            _profile_runtime_scope=scope,
            _load_profile_secret_scope=lambda home: {
                "ASSISTHUB_WECOM_OWNER_USERID": "configured-owner-for-test"})
        self.patches = [
            patch.dict(sys.modules, {"gateway.run": self.gateway}),
            patch.object(hermes_constants, "get_hermes_home", return_value=self.home),
            patch.object(hermes_constants, "get_process_hermes_home", return_value=self.home),
            patch.dict(os.environ, {"ASSISTHUB_WECOM_OWNER_USERID": "wrong-ambient-profile-owner"}),
            patch.object(probe, "WAIT_SECONDS", 0.12),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.ordinary = _ApprovalEntry({"request_id": "ordinary-request"})
        with approval._lock:
            self.original_queues = dict(approval._gateway_queues)
            self.original_notifiers = dict(approval._gateway_notify_cbs)
            self.policy = repr((approval._pending, approval._session_approved, approval._session_yolo,
                                approval._permanent_approved, approval._denial_tally))
            approval._gateway_queues["ordinary"] = [self.ordinary]

    def select_adapter(self, platform, profile):
        self.assertEqual(SCOPE.get(), "default")
        self.assertEqual((platform, profile), (Platform.WECOM, "default"))
        self.selected.append((platform, profile))
        return self.adapter

    async def asyncTearDown(self):
        for callback in self.ctx.cleanups:
            callback()
        await asyncio.sleep(0.02)
        with approval._lock:
            self.assertIs(approval._gateway_queues["ordinary"][0], self.ordinary)
            self.assertFalse(self.ordinary.event.is_set())
            self.assertEqual(approval._gateway_notify_cbs, self.original_notifiers)
            self.assertEqual(repr((approval._pending, approval._session_approved, approval._session_yolo,
                                   approval._permanent_approved, approval._denial_tally)), self.policy)
            self.assertEqual(set(approval._gateway_queues), set(self.original_queues) | {"ordinary"})
            approval._gateway_queues.clear()
            approval._gateway_queues.update(self.original_queues)
        self.assertEqual(set(self.adapter._wecom_approval_cards), {"ordinary-token"})
        self.assertEqual(set(self.adapter._wecom_card_claims), {("ordinary", "owner", "ordinary-token")})

    def arm(self, run_id="test-run-1", **extra):
        value = {"run_id": run_id, "expires_at": probe.time.time() + 300, **extra}
        self.marker.write_text(json.dumps(value))
        self.marker.chmod(0o600)

    async def finish(self):
        for _ in range(100):
            await asyncio.sleep(0.01)
            if self.result.exists():
                data = json.loads(self.result.read_text())
                if data["timestamps"].get("finished_at"):
                    self.assertEqual(stat.S_IMODE(self.result.stat().st_mode), 0o600)
                    self.assertTrue(data["simulation_only"])
                    self.assertIs(data["real_executor_called"], False)
                    self.assertNotIn("SECRET", self.result.read_text())
                    self.assertNotIn("configured-owner", self.result.read_text())
                    return data
        self.fail("no terminal receipt")

    async def test_no_marker_is_completely_inert(self):
        probe.register(self.ctx)
        await asyncio.sleep(0.02)
        self.assertFalse(self.result.exists())
        self.assertEqual(self.ctx.cleanups, [])
        self.assertEqual(self.selected, [])

    async def test_wrong_profile_does_not_even_read_home(self):
        self.arm()
        with patch.object(hermes_constants, "get_hermes_home", side_effect=AssertionError):
            probe.register(Context("office"))
        self.assertFalse(self.result.exists())

    async def test_invalid_markers_are_rejected(self):
        for extra in ({"expires_at": 0}, {"expires_at": float("nan")},
                      {"expires_at": True}, {"run_id": "../../oops"},
                      {"run_id": "x" * 129}, {"command": "arbitrary"},
                      {"chat": "someone"}, {"output_path": "/tmp/other"}):
            with self.subTest(extra=extra):
                self.arm(**extra)
                probe.register(self.ctx)
                self.assertFalse(self.result.exists())
        self.assertEqual(self.adapter.sent, [])

    async def test_symlink_fifo_hardlink_and_world_writable_marker_rejected(self):
        target = self.home / "target"
        target.write_text('{}')
        self.marker.symlink_to(target)
        probe.register(self.ctx)
        self.marker.unlink()
        os.mkfifo(self.marker)
        probe.register(self.ctx)
        self.marker.unlink()
        os.link(target, self.marker)
        probe.register(self.ctx)
        self.marker.unlink()
        self.arm()
        self.marker.chmod(0o666)
        probe.register(self.ctx)
        self.assertFalse(self.result.exists())

    async def test_wrong_uid_rejected(self):
        self.arm()
        with patch.object(probe.os, "geteuid", return_value=os.geteuid() + 1):
            probe.register(self.ctx)
        self.assertFalse(self.result.exists())

    async def test_real_resolver_records_confirmation_and_exact_prompt(self):
        self.arm()
        probe.register(self.ctx)
        data = await self.finish()
        self.assertEqual((data["status"], data["resolved"], data["choice"]), ("PASS", True, "once"))
        prompt, = self.adapter.sent
        self.assertEqual(prompt.text, "安全审批验收")
        self.assertEqual(prompt.command, "模拟审批：不执行交易")
        self.assertEqual(prompt.description, "仅记录确认或拒绝，不调用交易或终端")
        self.assertTrue(prompt.smart_denied)
        self.assertEqual(prompt.actions, [("确认", "once", "primary"), ("拒绝", "deny", "danger")])
        self.assertEqual(data["request_id"], prompt.metadata["_wecom_approval_request_id"])

    async def test_real_resolver_denial_is_a_completed_simulation(self):
        self.arm()
        self.adapter.mode = "deny"
        probe.register(self.ctx)
        data = await self.finish()
        self.assertEqual((data["status"], data["choice"]), ("PASS", "deny"))

    async def test_failed_send_exception_timeout_and_event_only_never_pass(self):
        for i, mode in enumerate(("fail", "fail_resolved", "raise", "wait", "hang", "event_only",
                                  "forged_result", "session", "always")):
            with self.subTest(mode=mode):
                self.arm(f"failure-{i}")
                self.adapter.mode = mode
                probe.register(self.ctx)
                data = await self.finish()
                self.assertEqual(data["status"], "FAIL")
                self.assertFalse(data["resolved"])
                self.assertIsNone(data["choice"])

    async def test_duplicate_registration_reload_and_old_run_never_resend(self):
        self.arm()
        probe.register(self.ctx)
        probe.register(self.ctx)
        await self.finish()
        self.arm()  # Restoring the original unconsumed marker cannot replay.
        probe.register(self.ctx)
        self.assertEqual(len(self.adapter.sent), 1)
        self.arm("second-run")
        probe.register(self.ctx)
        await self.finish()
        self.arm()
        probe.register(self.ctx)
        self.assertEqual(len(self.adapter.sent), 2)

    async def test_unload_only_cancels_synthetic_entry(self):
        self.arm()
        self.adapter.mode = "wait"
        probe.register(self.ctx)
        await asyncio.wait_for(self.adapter.started.wait(), 1)
        for callback in self.ctx.cleanups:
            callback()
        data = await self.finish()
        self.assertEqual((data["status"], data["outcome"]), ("FAIL", "unloaded"))
        prompt, = self.adapter.sent
        self.assertEqual(approval.resolve_gateway_approval(
            prompt.session_key, "once", request_id=data["request_id"]), 0)

    async def test_unload_before_launch_never_sends(self):
        self.arm()
        probe.register(self.ctx)
        self.ctx.cleanups[0]()
        data = await self.finish()
        self.assertEqual(data["outcome"], "unloaded")
        self.assertEqual(self.adapter.sent, [])

    async def test_cancel_before_coroutine_first_step_releases_receipt(self):
        self.arm()
        original = self.ctx.spawn_task

        def spawn_and_cancel(coro, *, name=None):
            task = original(coro, name=name)
            task.cancel()
            return task

        self.ctx.spawn_task = spawn_and_cancel
        probe.register(self.ctx)
        data = await self.finish()
        self.assertEqual(data["status"], "FAIL")
        self.assertEqual(self.adapter.sent, [])

    async def test_unload_during_send_removes_only_own_card(self):
        self.arm()
        self.adapter.mode = "hang"
        probe.register(self.ctx)
        await asyncio.wait_for(self.adapter.started.wait(), 1)
        self.ctx.cleanups[0]()
        data = await self.finish()
        self.assertEqual(data["outcome"], "unloaded")
        self.assertFalse(data["send_success"])

    async def test_real_resolver_preserves_other_entry_even_in_synthetic_queue(self):
        self.arm()
        self.adapter.mode = "wait"
        probe.register(self.ctx)
        await asyncio.wait_for(self.adapter.started.wait(), 1)
        prompt, = self.adapter.sent
        other = _ApprovalEntry({"request_id": "other-independent-request"})
        with approval._lock:
            approval._gateway_queues[prompt.session_key].append(other)
        self.assertEqual(approval.resolve_gateway_approval(
            prompt.session_key, "once", request_id=prompt.metadata["_wecom_approval_request_id"]), 1)
        data = await self.finish()
        self.assertEqual(data["status"], "PASS")
        with approval._lock:
            self.assertEqual(approval._gateway_queues.pop(prompt.session_key), [other])
        self.assertFalse(other.event.is_set())

    async def test_send_boundary_receipt_failure_prevents_send(self):
        self.arm()
        original = probe._write
        calls = 0

        def fail_third(fd, value):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("SECRET boundary write error")
            return original(fd, value)

        with patch.object(probe, "_write", side_effect=fail_third):
            probe.register(self.ctx)
            data = await self.finish()
        self.assertEqual(data["outcome"], "runtime_error")
        self.assertEqual(self.adapter.sent, [])

    async def test_invalid_existing_receipt_is_not_reset(self):
        self.arm()
        self.result.write_text('{"unrelated":"preserve"}')
        self.result.chmod(0o600)
        probe.register(self.ctx)
        self.assertEqual(json.loads(self.result.read_text()), {"unrelated": "preserve"})
        self.assertEqual(self.adapter.sent, [])

    async def test_no_default_scoped_owner_never_uses_ambient_owner(self):
        self.arm()
        self.gateway._load_profile_secret_scope = lambda home: {}
        probe.register(self.ctx)
        data = await self.finish()
        self.assertEqual(data["outcome"], "owner_unconfigured")
        self.assertEqual(self.adapter.sent, [])

    async def test_reimport_cannot_replay_consumed_run(self):
        self.arm()
        probe.register(self.ctx)
        await self.finish()
        self.arm()
        reloaded = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(reloaded)
        reloaded.register(self.ctx)
        self.assertEqual(len(self.adapter.sent), 1)

    async def test_loader_thread_registration_hops_to_existing_gateway_loop(self):
        self.arm()
        await asyncio.to_thread(probe.register, self.ctx)
        data = await self.finish()
        self.assertEqual(data["status"], "PASS")
        self.assertEqual(len(self.adapter.sent), 1)

    async def test_session_collision_is_not_overwritten(self):
        self.arm()
        session = "wecom-acceptance:test-run-1"
        other = _ApprovalEntry({"request_id": "preexisting"})
        approval._gateway_queues[session] = [other]
        probe.register(self.ctx)
        data = await self.finish()
        self.assertEqual(data["outcome"], "session_collision")
        self.assertEqual(approval._gateway_queues.pop(session), [other])
        self.assertFalse(other.event.is_set())
        self.assertEqual(self.adapter.sent, [])

    async def test_foreign_primary_or_home_never_sends(self):
        self.arm()
        self.runner._primary_profile_name = "office"
        probe.register(self.ctx)
        self.assertEqual((await self.finish())["outcome"], "runtime_unavailable")
        self.arm("foreign-home")
        self.runner._primary_profile_name = "default"
        self.runner._served_profile_homes = {"default": self.home / "other"}
        probe.register(self.ctx)
        self.assertEqual((await self.finish())["outcome"], "runtime_unavailable")
        self.assertEqual(self.adapter.sent, [])

    async def test_missing_runner_and_unpatched_adapter_fail_closed(self):
        self.arm()
        self.gateway._gateway_runner_ref = lambda: None
        probe.register(self.ctx)
        data = await self.finish()
        self.assertEqual(data["outcome"], "runtime_unavailable")
        self.gateway._gateway_runner_ref = lambda: self.runner
        self.arm("unpatched")
        self.adapter._WECOM_TEMPLATE_CARDS = False
        probe.register(self.ctx)
        data = await self.finish()
        self.assertEqual(data["outcome"], "adapter_unavailable")
        self.assertEqual(self.adapter.sent, [])

    async def test_unsafe_receipt_never_overwritten(self):
        self.arm()
        target = self.home / "private-unrelated"
        target.write_text("preserve-me")
        self.result.symlink_to(target)
        probe.register(self.ctx)
        self.assertEqual(target.read_text(), "preserve-me")
        self.assertEqual(self.adapter.sent, [])

    async def test_receipt_io_failure_prevents_send(self):
        self.arm()
        with patch.object(probe.os, "fsync", side_effect=OSError("SECRET")):
            probe.register(self.ctx)
        await asyncio.sleep(0.03)
        self.assertEqual(self.adapter.sent, [])

    def test_no_executor_import_or_call_surface(self):
        import ast
        tree = ast.parse(SOURCE.read_text())
        forbidden = {"subprocess", "socket", "requests", "httpx", "terminal_tool", "binance"}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
                self.assertFalse(set(n.split('.')[0] for n in names if n) & forbidden)
            if isinstance(node, ast.Call):
                name = getattr(node.func, "attr", getattr(node.func, "id", ""))
                self.assertNotIn(name, {"eval", "exec", "system", "popen", "unregister_gateway_notify",
                                        "clear_session", "resolve_gateway_approval", "approve_permanent",
                                        "enable_session_yolo"})


if __name__ == "__main__":
    unittest.main()
