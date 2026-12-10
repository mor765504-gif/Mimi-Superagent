"""P0 End-to-End Seam Tests: UnifiedAgentLoop, HTTP/SSE Server (8 endpoints), lineage.sock, HermesClient, Privacy Bypass, Eval Runner."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from deploy.hermes.ui26_native_turn import LineageVerifierPort
from deploy.mimi_cli.mimi_onboarding import normalize_model_roles_projection, resolve_harness_backend
try:
    from server.features.target_role.feature import ChatService
    from server.features.target_role.hermes import HermesClient
except ModuleNotFoundError:
    from frontend.server.features.target_role.feature import ChatService
    from frontend.server.features.target_role.hermes import HermesClient
from runtime.mimi_harness.contracts import (
    AuthorityContext,
    BudgetLimits,
    EffectLevel,
    ExecutionMode,
    ToolDescriptor,
)
from runtime.mimi_harness.effects import ToolExecutor, ToolRegistry
from runtime.mimi_harness.eval_runner import run_eval_suite
from runtime.mimi_harness.loop import UnifiedAgentLoop
from runtime.mimi_harness.policy import PolicyConfig
from runtime.mimi_harness.privacy.detectors import ExplicitAssetAndRegexDetector
from runtime.mimi_harness.privacy.gateway import PrivacyGateway
from runtime.mimi_harness.providers import ProviderChunk, ProviderRoute, UnifiedProviderClient
from runtime.mimi_harness.server import MimiHarnessServer


class TestLoopAndHttpSeam(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_server_8_endpoints_and_lineage_sock_via_real_hermes_client(self) -> None:
        seen_wire: list[dict] = []

        def _mock_transport(route: ProviderRoute, body: dict):
            seen_wire.append(body)
            msgs = body.get("messages") or body.get("input") or []
            last_user = ""
            for m in reversed(msgs):
                if m.get("role") == "user":
                    last_user = str(m.get("content", ""))
                    break
            reply = f"Model({route.model_id}): confirmed {last_user}"
            for i in range(0, len(reply), 5):
                yield ProviderChunk(kind="text_delta", text=reply[i : i + 5])
            yield ProviderChunk(kind="completed", finish_reason="stop")

        privacy = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()])
        loop = UnifiedAgentLoop(
            provider_client=UnifiedProviderClient(stream_transport=_mock_transport),
            tool_executor=ToolExecutor(ToolRegistry(), privacy_gateway=privacy),
            privacy_gateway=privacy,
            policy=PolicyConfig(genui_arm="B"),
        )
        route = ProviderRoute(
            provider_id="openai",
            protocol="openai_responses",
            base_url="http://127.0.0.1:0/v1",
            model_id="gpt-6.2-sol",
            reasoning_effort="high",
        )
        sock_dir = self.root / "sock"
        sock_dir.mkdir(mode=0o700)
        lineage_sock = sock_dir / "lineage.sock"

        srv = MimiHarnessServer(
            loop=loop,
            default_route=route,
            bearer_token="test-bearer-secret-token",
            profile="default",
            lineage_socket_path=lineage_sock,
        ).start()
        try:
            client = HermesClient(srv.base_url, {"Authorization": "Bearer test-bearer-secret-token"})

            # 1. POST/GET /api/sessions
            created = client.open("POST", "/api/sessions", {"session_id": "sess-root"})
            self.assertEqual(created["session_id"], "sess-root")
            listed = client.open("GET", "/api/sessions")
            self.assertTrue(any(s["session_id"] == "sess-root" for s in listed["data"]))

            # 2. POST /api/sessions/{sid}/chat (sync) with sensitive email -> redacted on wire, restored in response
            sync_res = client.open(
                "POST",
                "/api/sessions/sess-root/chat",
                {"message": "Email ceo@private-firm.io please", "model": "gpt-6.2-sol", "model_options": {"reasoning": {"effort": "high"}}},
            )
            self.assertEqual(sync_res["status"], "completed")
            self.assertIn("ceo@private-firm.io", sync_res["message"]["content"])
            self.assertEqual(sync_res["native_message_identity"]["native_identity"], "verified")
            self.assertIsNotNone(sync_res["native_message_identity"]["message_id"])
            self.assertIn("committed-row", sync_res)
            # Wire payload NEVER saw raw email!
            self.assertNotIn("ceo@private-firm.io", json.dumps(seen_wire[-1]))
            self.assertEqual(seen_wire[-1]["reasoning"]["effort"], "high")

            # 3. GET /api/sessions/{sid}/messages
            hist = client.open("GET", "/api/sessions/sess-root/messages")
            self.assertEqual(hist["session_id"], "sess-root")
            self.assertEqual(len(hist["data"]), 2)
            self.assertEqual(hist["data"][1]["native_message_identity"]["native_identity"], "verified")

            # 4. POST /api/sessions/{sid}/chat/stream with X-Mimi-Run-Control: detach
            stream_client = (
                client.with_headers({"X-Mimi-Run-Control": "detach"})
                if hasattr(client, "with_headers")
                else HermesClient(srv.base_url, {**client.headers, "X-Mimi-Run-Control": "detach"})
            )
            resp = stream_client.open("POST", "/api/sessions/sess-root/chat/stream", {"message": "Stream hello"}, stream=True)
            raw_sse = resp.read().decode("utf-8")
            resp.close()
            self.assertIn("event: run.started", raw_sse)
            self.assertIn("event: assistant.delta", raw_sse)
            self.assertIn("event: assistant.completed", raw_sse)
            self.assertIn("event: run.completed", raw_sse)
            self.assertIn("event: done", raw_sse)
            self.assertIn('"native_identity": "verified"', raw_sse)

            # Extract run_id from run.started
            run_id = None
            for block in raw_sse.strip().split("\n\n"):
                if "event: run.started" in block:
                    for line in block.splitlines():
                        if line.startswith("data:"):
                            run_id = json.loads(line[5:])["run_id"]
            self.assertIsNotNone(run_id)

            # 5. GET /v1/runs/{run_id} & 6. GET /v1/runs/{run_id}/events?after_seq=1
            run_info = (
                client.get_run(run_id)
                if hasattr(client, "get_run")
                else client.open("GET", f"/v1/runs/{run_id}")
            )
            self.assertEqual(run_info["status"], "completed")
            replay = client.open("GET", f"/v1/runs/{run_id}/events?after_seq=1", stream=True)
            replay_sse = replay.read().decode("utf-8")
            replay.close()
            self.assertNotIn("event: run.started", replay_sse)
            self.assertIn("event: run.completed", replay_sse)

            # 7. POST /v1/runs/{run_id}/stop (idempotent)
            stopped = (
                client.stop_run(run_id, {"request_key": "stop-1"})
                if hasattr(client, "stop_run")
                else client.open("POST", f"/v1/runs/{run_id}/stop", {"request_key": "stop-1"})
            )
            self.assertTrue(stopped["ok"])

            # 8. LineageVerifierPort over real AF_UNIX lineage.sock!
            child_sid = srv.sessions.rotate_session("sess-root", "sess-rot-1")
            verifier = LineageVerifierPort(path=srv.lineage_server.socket_path, native_uid=os.getuid())
            verified = verifier(
                {"hermes_profile": "default", "reserved_native_sid": "sess-root"},
                "sess-root",
                child_sid,
            )
            self.assertTrue(verified)
        finally:
            srv.close()

    def test_dialogue_non_convergence_and_budget_fuse(self) -> None:
        privacy = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()])
        auth = AuthorityContext("u", "default", "local", "s-bud", "session:s-bud")
        route = ProviderRoute("mock", "openai_chat", "http://127.0.0.1:0/v1", "mock-1")

        # Pure dialogue returns DIALOGUE mode in 1 step
        loop_dlg = UnifiedAgentLoop(
            provider_client=UnifiedProviderClient(
                stream_transport=lambda r, b: iter([
                    ProviderChunk("text_delta", "Let us explore both hypotheses."),
                    ProviderChunk("completed", finish_reason="stop"),
                ])
            ),
            tool_executor=ToolExecutor(ToolRegistry(), privacy_gateway=privacy),
            privacy_gateway=privacy,
        )
        out_dlg = loop_dlg.run_turn(user_message="聊聊语用学", authority=auth, route=route)
        self.assertEqual(out_dlg.status, "completed")
        self.assertEqual(out_dlg.mode, ExecutionMode.DIALOGUE)
        self.assertEqual(out_dlg.steps_executed, 1)

        # Endless tool calls trigger max_steps budget fuse deterministically
        reg = ToolRegistry([
            ToolDescriptor(
                name="ping",
                summary="Ping",
                schema={"type": "object"},
                effect_level=EffectLevel.E0_READ_ONLY,
                handler=lambda a, au: {"pong": True},
            )
        ])
        trace_file = self.root / "trace.jsonl"
        loop_fuse = UnifiedAgentLoop(
            provider_client=UnifiedProviderClient(
                stream_transport=lambda r, b: iter([
                    ProviderChunk("tool_call", tool_call={"tool_name": "ping", "arguments": {}}),
                    ProviderChunk("completed", finish_reason="tool_calls"),
                ])
            ),
            tool_executor=ToolExecutor(reg, privacy_gateway=privacy),
            privacy_gateway=privacy,
            budgets=BudgetLimits(max_steps=2, max_tool_calls=10),
            trace_path=trace_file,
        )
        out_fuse = loop_fuse.run_turn(user_message="loop forever", authority=auth, route=route)
        self.assertEqual(out_fuse.status, "failed")
        self.assertEqual(out_fuse.error_code, "BUDGET_STEPS_EXCEEDED")
        self.assertEqual(out_fuse.steps_executed, 2)
        lines = [json.loads(l) for l in trace_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(rec["persisted"] and rec["request_included"] and rec["step_observed"] for rec in lines))

    def test_frontend_outer_privacy_bypass_and_onboarding_switch(self) -> None:
        # When harness_backend='unified', ChatService._privacy_controller() MUST return None (single boundary)
        svc_unified = ChatService({"harness_backend": "unified", "privacy_mode": "required"})
        self.assertIsNone(svc_unified._privacy_controller())

        svc_boundary = ChatService({"privacy_boundary": "harness", "privacy_mode": "required"})
        self.assertIsNone(svc_boundary._privacy_controller())

        # Onboarding defaults to 'unified' after live Zero-Hermes verification; 'hermes' rollback remains supported
        self.assertEqual(resolve_harness_backend({}, env={}), "unified")
        self.assertEqual(resolve_harness_backend({}, env={"MIMI_HARNESS_BACKEND": "hermes"}), "hermes")
        self.assertEqual(resolve_harness_backend({}, env={"MIMI_HARNESS_BACKEND": "unified"}), "unified")
        roles = normalize_model_roles_projection(
            {"coordinator": {"provider_id": "openai", "model_id": "gpt-6.2-sol", "reasoning_effort": "high"}},
            fallback_provider="deepseek",
            fallback_model="deepseek-flash",
        )
        self.assertEqual(roles["coordinator"]["model_id"], "gpt-6.2-sol")
        self.assertEqual(roles["coordinator"]["reasoning_effort"], "high")

    def test_eval_runner_deterministic_smoke_and_redacted_export(self) -> None:
        out_dir = self.root / "eval_smoke"
        summary = run_eval_suite(mode="deterministic", out_dir=out_dir, arm="B", limit=3)
        self.assertEqual(summary["scenario_count"], 3)
        self.assertEqual(summary["completed_count"], 3)
        self.assertEqual(summary["plain_text_bug_count"], 0)
        self.assertGreaterEqual(summary["total_placeholders_redacted"], 2)
        pub_text = Path(summary["public_redacted_trace_path"]).read_text(encoding="utf-8")
        # Public export MUST NOT leak raw synthetic email or private asset codename
        self.assertNotIn("test.user@example.com", pub_text)
        self.assertNotIn("alice@example.com", pub_text)
        self.assertNotIn("Project-Aurora-Secret-Roadmap", pub_text)

    def test_session_sqlite_persistence_and_responses_tool_items(self) -> None:
        from runtime.mimi_harness.providers import build_wire_request
        from runtime.mimi_harness.server import SessionLineageStore

        db_file = self.root / "sessions.sqlite3"
        s1 = SessionLineageStore(profile="default", db_path=db_file)
        s1.ensure_session("sess-persist")
        s1.append_message("sess-persist", role="user", content="hello")
        s1.append_message(
            "sess-persist",
            role="assistant",
            content="world",
            native_message_identity={"native_identity": "verified", "run_id": "r1"},
        )
        child = s1.rotate_session("sess-persist", "sess-persist-child")
        s1.close()

        s2 = SessionLineageStore(profile="default", db_path=db_file)
        try:
            self.assertTrue(s2.has_session("sess-persist"))
            self.assertEqual(s2.get_chain("sess-persist"), ["sess-persist", child])
            msgs = s2.get_messages("sess-persist")
            self.assertEqual(len(msgs), 2)
            self.assertEqual(msgs[1]["native_message_identity"]["native_identity"], "verified")
        finally:
            s2.close()

        route = ProviderRoute("openai-codex", "codex_responses", "https://chatgpt.com/backend-api/codex/responses", "gpt-5.3-codex")
        url, hdrs, body = build_wire_request(
            route,
            instructions="sys",
            messages=[
                {"role": "user", "content": "find x"},
                {"role": "assistant", "content": "", "tool_calls": [{"call_id": "call_1", "name": "search_query", "arguments": {"q": "x"}}]},
                {"role": "tool", "tool_call_id": "call_1", "content": "found 42"},
            ],
        )
        self.assertEqual(url, "https://chatgpt.com/backend-api/codex/responses")
        self.assertFalse(body["store"])
        self.assertEqual(hdrs["Accept"], "text/event-stream")
        self.assertEqual([it.get("type") for it in body["input"][1:]], ["function_call", "function_call_output"])


if __name__ == "__main__":
    unittest.main()
