"""End-to-end verification for Zero-Hermes `build_unified_application` + Phase 1-3 APIs."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = Path(__file__).resolve().parents[1]
for p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from runtime.mimi_harness.computer.cua_desktop import UserTakeoverActiveError  # noqa: E402
from runtime.mimi_harness.privacy.gateway import PrivacyRefusal  # noqa: E402
from runtime.mimi_harness.providers import ProviderChunk, ProviderRoute  # noqa: E402
from server.app import Request  # noqa: E402
from server.unified_factory import build_unified_application  # noqa: E402


class UnifiedFrontendServerTests(unittest.TestCase):
    def test_unified_context_chat_privacy_providers_and_computer_use(self) -> None:
        seen_bodies: list[dict] = []

        def mock_transport(_route: ProviderRoute, body: dict):
            seen_bodies.append(json.loads(json.dumps(body, ensure_ascii=False)))
            yield ProviderChunk(kind="text_delta", text="收到：已处理。")

        with tempfile.TemporaryDirectory() as tmp:
            state_root = Path(tmp) / "state"
            app, cleanup = build_unified_application(
                FRONTEND_DIR,
                state_root,
                provider_transport=mock_transport,
                default_route=ProviderRoute(
                    provider_id="openai-codex",
                    protocol="codex_responses",
                    base_url="http://127.0.0.1:0/mock",
                    model_id="gpt-6.2-sol",
                    reasoning_effort="high",
                ),
            )
            try:
                # 1. /api/context reports unified backend + harness privacy boundary
                status, ctx = app.handle(Request("GET", "/api/context", {}, {}))
                self.assertEqual(status, 200)
                self.assertEqual(ctx["harness"]["backend"], "unified")
                self.assertEqual(ctx["harness"]["privacy_boundary"], "harness")
                self.assertTrue(ctx["harness"]["zero_hermes"])

                # 2. /api/features/providers exposes pi_sdk + reserved google-ai-ultra
                st_prov, prov = app.handle(Request("GET", "/api/features/providers", {}, {}))
                self.assertEqual(st_prov, 200, prov)
                self.assertIn("pi_sdk", prov)
                subs = prov["catalog_by_group"]["subscriptions"]
                google_ultra = [p for p in subs if p["provider_id"] == "google-ai-ultra"]
                self.assertEqual(len(google_ultra), 1)
                self.assertTrue(google_ultra[0].get("reserved"))

                # 3. Privacy assets & watchlist CRUD syncs live detector + masks values on readback
                st_a1, priv1 = app.handle(
                    Request(
                        "POST",
                        "/api/features/preferences/privacy/assets",
                        {},
                        {},
                        json={"label": "ProjectCodename", "value": "SECRET-ALPHA-9988"},
                    )
                )
                self.assertEqual(st_a1, 200, priv1)
                self.assertEqual(len(priv1["private_assets"]), 1)
                self.assertNotIn("SECRET-ALPHA-9988", json.dumps(priv1))
                self.assertEqual(priv1["engine_details"]["active_mode"], "rules_and_assets")

                st_w1, priv2 = app.handle(
                    Request(
                        "POST",
                        "/api/features/preferences/privacy/watchlist",
                        {},
                        {},
                        json={"term": "ACME-MERGER-X", "category": "business"},
                    )
                )
                self.assertEqual(st_w1, 200, priv2)
                self.assertEqual(len(priv2["watchlist_terms"]), 1)

                # Create unified session and verify outbound redaction + live response
                st_s, created = app.handle(
                    Request("POST", "/api/features/target_role/sessions", {}, {}, json={"title": "Unified Test"})
                )
                self.assertEqual(st_s, 201, created)
                sid = created["session"]["id"]

                st_chat, chat_res = app.handle(
                    Request(
                        "POST",
                        f"/api/features/target_role/sessions/{sid}/chat/stream",
                        {},
                        {},
                        json={"message": "Summarize SECRET-ALPHA-9988 and ACME-MERGER-X"},
                    )
                )
                self.assertEqual(st_chat, 200, chat_res)
                # Synchronous chat/stream returns SSE queue or response; confirm SSE emits assistant.completed
                chunks = b"".join(chat_res.body if hasattr(chat_res, "body") else chat_res)
                self.assertIn(b"assistant.completed", chunks)
                self.assertTrue(seen_bodies)
                wire_dump = json.dumps(seen_bodies[-1], ensure_ascii=False)
                self.assertNotIn("SECRET-ALPHA-9988", wire_dump)
                self.assertNotIn("ACME-MERGER-X", wire_dump)

                # Fail-closed PrivacyRefusal propagates structured 422 PRIVACY_GATEWAY_REFUSED
                orig_redact = app.services["harness_privacy_gateway"].redact_payload

                def fail_redact(*_args, **_kwargs):
                    raise PrivacyRefusal("forced_coverage_incomplete")

                app.services["harness_privacy_gateway"].redact_payload = fail_redact
                try:
                    req_sync = Request(
                        "POST",
                        f"/api/features/target_role/sessions/{sid}/chat",
                        {},
                        {},
                        json={"message": "trigger privacy refusal"},
                    )
                    req_sync.u01_stream = False
                    # Call non-streaming via target_role service to verify ApiError normalization
                    service = app.services["target_role_adapter"]
                    auth = app.auth_provider(req_sync)
                    req_sync.auth = auth
                    with self.assertRaises(Exception) as caught:
                        service.chat(req_sync, sid)
                    self.assertEqual(getattr(caught.exception, "code", None), "PRIVACY_GATEWAY_REFUSED")
                    self.assertEqual(getattr(caught.exception, "status", None), 422)
                finally:
                    app.services["harness_privacy_gateway"].redact_payload = orig_redact

                # Remove private asset and confirm live detector removes it
                asset_id = priv2["private_assets"][0]["id"]
                st_del, priv3 = app.handle(
                    Request("DELETE", f"/api/features/preferences/privacy/assets/{asset_id}", {}, {})
                )
                self.assertEqual(st_del, 200, priv3)
                self.assertEqual(priv3["private_assets"], [])

                # 4. Computer Use noVNC takeover lock & release
                st_vs, vs = app.handle(Request("GET", "/api/features/browser_runtime/vnc/status", {}, {}))
                self.assertEqual(st_vs, 200, vs)
                self.assertFalse(vs["vnc"]["takeover_active"])

                st_vt, vt = app.handle(Request("POST", "/api/features/browser_runtime/vnc/takeover", {}, {}, json={}))
                self.assertEqual(st_vt, 200, vt)
                self.assertTrue(vt["vnc"]["takeover_active"])
                with self.assertRaises(UserTakeoverActiveError):
                    app.services["vnc_takeover_session"].assert_agent_input_allowed()

                st_vr, vr = app.handle(Request("POST", "/api/features/browser_runtime/vnc/release", {}, {}, json={}))
                self.assertEqual(st_vr, 200, vr)
                self.assertFalse(vr["vnc"]["takeover_active"])
                app.services["vnc_takeover_session"].assert_agent_input_allowed()

                # 5. One-shot ProfileImporter filters to authorized domains & never echoes cookies
                st_pi1, pi1 = app.handle(Request("GET", "/api/features/browser_runtime/profile-import/status", {}, {}))
                self.assertEqual(st_pi1, 200, pi1)
                self.assertTrue(pi1["needs_first_launch_prompt"])

                st_pir, pir = app.handle(
                    Request(
                        "POST",
                        "/api/features/browser_runtime/profile-import/run",
                        {},
                        {},
                        json={
                            "source_browser": "chrome",
                            "authorized_domains": ["github.com"],
                            "cookies": [
                                {"name": "gh_sess", "value": "RAW-SECRET-COOKIE", "domain": ".github.com"},
                                {"name": "other", "value": "UNWANTED", "domain": ".evil.example"},
                            ],
                        },
                    )
                )
                self.assertEqual(st_pir, 200, pir)
                self.assertEqual(pir["imported_cookie_count"], 1)
                self.assertEqual(pir["imported_origins"], ["github.com"])
                self.assertFalse(pir["needs_first_launch_prompt"])
                self.assertFalse(pir["continuous_sync"])
                self.assertNotIn("RAW-SECRET-COOKIE", json.dumps(pir))

                # 6. Zero-Hermes workshop_hold_stop binding + workshop_redo fine-line task snapshot
                st_hb, hb = app.handle(Request("GET", "/api/features/workshop_hold_stop/binding", {}, {}))
                self.assertEqual(st_hb, 200, hb)
                self.assertTrue(hb["configured"])
                app.services["workshop_control"].upsert_task(
                    task_id="fix/R7",
                    goal="将细线视图接入统一工作台",
                    state="RUNNING",
                    owner="Sol",
                    attempt_state="EXITED",
                    quiet=True,
                )
                st_wt, wt = app.handle(Request("GET", "/api/features/workshop_redo/tasks", {}, {}))
                self.assertEqual(st_wt, 200, wt)
                self.assertEqual(len(wt["tasks"]), 1)
                self.assertEqual(wt["tasks"][0]["task_id"], "fix/R7")
            finally:
                cleanup()


if __name__ == "__main__":
    unittest.main()
