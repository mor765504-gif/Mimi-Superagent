"""Unit and integration tests for Universal Cross-Provider Token Metering."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest

_HERE = Path(__file__).resolve()
REPO_ROOT = next(
    (p for p in _HERE.parents if (p / "frontend" / "docs" / "worklines" / "index.json").is_file()),
    _HERE.parents[3],
)
BACKEND_DIR = REPO_ROOT / "backend" if (REPO_ROOT / "backend" / "runtime").is_dir() else REPO_ROOT
FRONTEND_DIR = REPO_ROOT / "frontend"
for p in (str(BACKEND_DIR), str(REPO_ROOT), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from runtime.mimi_harness.contracts import (  # noqa: E402
    AuthorityContext,
    EffectLevel,
    EgressScope,
    RendererCapabilities,
    ToolDescriptor,
)
from runtime.mimi_harness.effects import ToolExecutor, ToolRegistry  # noqa: E402
from runtime.mimi_harness.loop import UnifiedAgentLoop  # noqa: E402
from runtime.mimi_harness.metering import (  # noqa: E402
    UniversalUsageLedger,
    classify_provider_family,
    normalize_usage,
)
from runtime.mimi_harness.privacy.detectors import ExplicitAssetAndRegexDetector  # noqa: E402
from runtime.mimi_harness.privacy.gateway import PrivacyGateway  # noqa: E402
from runtime.mimi_harness.providers import ProviderChunk, ProviderRoute, UnifiedProviderClient  # noqa: E402
from server.app import Request  # noqa: E402
from server.unified_factory import build_unified_application  # noqa: E402


class TestUniversalTokenMetering(unittest.TestCase):
    def test_provider_family_classification(self) -> None:
        self.assertEqual(classify_provider_family("openai-codex"), "openai")
        self.assertEqual(classify_provider_family("anthropic"), "anthropic")
        self.assertEqual(classify_provider_family("google-ai-ultra"), "google")
        self.assertEqual(classify_provider_family("deepseek"), "deepseek")
        self.assertEqual(classify_provider_family("xai", model_id="grok-4"), "xai")
        self.assertEqual(classify_provider_family("openrouter", base_url="https://openrouter.ai/api/v1"), "openrouter")
        self.assertEqual(classify_provider_family("ollama"), "local")
        self.assertEqual(classify_provider_family("mlx-local"), "local")
        self.assertEqual(classify_provider_family("custom", base_url="http://127.0.0.1:8080/v1"), "local")
        self.assertEqual(classify_provider_family("openai-codex", base_url="http://127.0.0.1:0/mock"), "openai")
        self.assertEqual(classify_provider_family("qwen"), "other")

    def test_anti_double_count_normalization_across_all_providers(self) -> None:
        # 1. Pi AI SDK unified shape
        u_pi = normalize_usage(
            {
                "input": 600,
                "output": 200,
                "cacheRead": 400,
                "cacheWrite": 100,
                "totalTokens": 1300,
                "cost": {"input": 0.001, "output": 0.002, "cacheRead": 0.0001, "cacheWrite": 0.0002, "total": 0.0033},
            },
            provider_id="openai",
            protocol="pi_sdk",
        )
        self.assertEqual(u_pi.input_tokens, 1100)
        self.assertEqual(u_pi.cached_input_tokens, 400)
        self.assertEqual(u_pi.cache_write_tokens, 100)
        self.assertEqual(u_pi.output_tokens, 200)
        self.assertEqual(u_pi.total_tokens, 1300)
        self.assertEqual(u_pi.cost_status, "known")
        self.assertAlmostEqual(u_pi.cost_usd or 0.0, 0.0033)

        # 2. OpenAI Chat / DeepSeek / xAI / OpenRouter: prompt_tokens ALREADY includes cached; completion_tokens ALREADY includes reasoning
        u_oai_chat = normalize_usage(
            {
                "prompt_tokens": 1000,
                "completion_tokens": 350,
                "prompt_cache_hit_tokens": 400,
                "completion_tokens_details": {"reasoning_tokens": 150},
            },
            provider_id="deepseek",
            protocol="openai_chat",
        )
        self.assertEqual(u_oai_chat.input_tokens, 1000)
        self.assertEqual(u_oai_chat.cached_input_tokens, 400)
        self.assertEqual(u_oai_chat.output_tokens, 350)
        self.assertEqual(u_oai_chat.reasoning_tokens, 150)
        self.assertEqual(u_oai_chat.total_tokens, 1350)  # NO double counting of cache or reasoning!

        # 3. OpenAI / Codex Responses: input_tokens ALREADY includes cached_tokens
        u_codex = normalize_usage(
            {
                "input_tokens": 1240,
                "output_tokens": 386,
                "input_tokens_details": {"cached_tokens": 420},
                "output_tokens_details": {"reasoning_tokens": 120},
            },
            provider_id="openai-codex",
            protocol="codex_responses",
        )
        self.assertEqual(u_codex.billing_mode, "subscription")
        self.assertEqual(u_codex.total_tokens, 1626)
        self.assertIsNone(u_codex.cost_usd)  # subscription keeps token count, does not invent $/token cost

        # 4. Anthropic Messages: input_tokens EXCLUDES cache_read and cache_creation -> must sum cleanly
        u_ant = normalize_usage(
            {
                "input_tokens": 300,
                "cache_read_input_tokens": 800,
                "cache_creation_input_tokens": 200,
                "output_tokens": 150,
            },
            provider_id="anthropic",
            protocol="anthropic_messages",
        )
        self.assertEqual(u_ant.input_non_cached, 300)
        self.assertEqual(u_ant.cached_input_tokens, 800)
        self.assertEqual(u_ant.cache_write_tokens, 200)
        self.assertEqual(u_ant.input_tokens, 1300)
        self.assertEqual(u_ant.total_tokens, 1450)
        self.assertEqual(u_ant.to_pi_usage_dict()["totalTokens"], 1450)

        # 5. Google Gemini: totalTokenCount accounts for prompt + candidates + thoughts cleanly
        u_gem = normalize_usage(
            {
                "promptTokenCount": 900,
                "cachedContentTokenCount": 250,
                "candidatesTokenCount": 200,
                "thoughtsTokenCount": 100,
                "totalTokenCount": 1200,
            },
            provider_id="google",
            protocol="gemini_generate",
        )
        self.assertEqual(u_gem.input_tokens, 900)
        self.assertEqual(u_gem.output_tokens, 300)
        self.assertEqual(u_gem.total_tokens, 1200)

        # 6. Local Ollama / MLX: records tokens normally with $0.00 known cost
        u_local = normalize_usage(
            {"prompt_tokens": 500, "completion_tokens": 120},
            provider_id="ollama",
            protocol="ollama_native",
        )
        self.assertEqual(u_local.provider_family, "local")
        self.assertEqual(u_local.billing_mode, "free")
        self.assertEqual(u_local.total_tokens, 620)
        self.assertEqual(u_local.cost_usd, 0.0)
        self.assertEqual(u_local.cost_status, "known")

        # 7. Unknown / missing usage: never fabricated!
        u_unknown = normalize_usage(None, provider_id="openai", protocol="openai_chat")
        self.assertEqual(u_unknown.usage_status, "unknown")
        self.assertIsNone(u_unknown.total_tokens)
        self.assertEqual(u_unknown.cost_status, "unknown")

        # 8. Byte estimate: clearly marked estimated; free/local gets $0.00 estimated cost, API without price table keeps cost_status="unknown"
        u_est = normalize_usage(None, provider_id="openai", protocol="openai_chat", estimated_bytes=401)
        self.assertEqual(u_est.usage_status, "estimated")
        self.assertEqual(u_est.total_tokens, 101)
        self.assertEqual(u_est.cost_status, "unknown")
        u_est_local = normalize_usage(None, provider_id="ollama", protocol="ollama_native", estimated_bytes=401)
        self.assertEqual(u_est_local.usage_status, "estimated")
        self.assertEqual(u_est_local.cost_status, "estimated")
        self.assertEqual(u_est_local.cost_usd, 0.0)

    def test_loop_multistep_and_failure_cancellation_recording(self) -> None:
        ledger = UniversalUsageLedger(":memory:")
        try:
            privacy = PrivacyGateway(detectors=[ExplicitAssetAndRegexDetector()])
            reg = ToolRegistry(
                [
                    ToolDescriptor(
                        name="ping",
                        group="diagnostics",
                        summary="ping",
                        schema={"type": "object", "properties": {}},
                        effect_level=EffectLevel.E0_READ_ONLY,
                        egress_scope=EgressScope.LOCAL_ONLY,
                        handler=lambda _args, _auth: {"ok": True},
                    )
                ]
            )

            call_idx = 0

            def multi_step_transport(_route: ProviderRoute, _body: dict):
                nonlocal call_idx
                call_idx += 1
                if call_idx == 1:
                    yield ProviderChunk("tool_call", tool_call={"call_id": "c1", "tool_name": "ping", "arguments": {}})
                    yield ProviderChunk("usage", usage={"input_tokens": 200, "output_tokens": 50})
                    yield ProviderChunk("completed", finish_reason="tool_calls")
                elif call_idx == 2:
                    yield ProviderChunk("text_delta", text="Done")
                    yield ProviderChunk("usage", usage={"input_tokens": 300, "output_tokens": 80})
                    yield ProviderChunk("completed", finish_reason="stop")
                else:
                    yield ProviderChunk("usage", usage={"input_tokens": 110, "output_tokens": 15})
                    yield ProviderChunk("error", error="upstream_502")

            loop = UnifiedAgentLoop(
                provider_client=UnifiedProviderClient(stream_transport=multi_step_transport),
                tool_executor=ToolExecutor(reg, privacy_gateway=privacy),
                privacy_gateway=privacy,
                usage_ledger=ledger,
                subsystem="main_agent",
            )
            auth = AuthorityContext("owner", "default", "local", "s1", "session:s1", grants=frozenset({"read"}))
            route = ProviderRoute("openai", "openai_responses", "https://api.openai.com/v1", "gpt-5")

            out_ok = loop.run_turn(user_message="run ping", authority=auth, route=route, run_id="run_ok")
            self.assertEqual(out_ok.status, "completed")
            # Accumulated across both steps (500 input + 130 output = 630)
            self.assertEqual(out_ok.usage["totalTokens"], 630)
            self.assertEqual(out_ok.usage["input_tokens"], 500)
            self.assertEqual(out_ok.usage["output_tokens"], 130)

            out_fail = loop.run_turn(user_message="trigger err", authority=auth, route=route, run_id="run_err", subsystem="subagent")
            self.assertEqual(out_fail.status, "failed")
            self.assertEqual(out_fail.usage["totalTokens"], 125)

            stats = ledger.aggregate_stats()
            self.assertEqual(stats["lifetime_tokens"], 755)
            self.assertEqual(stats["total_calls"], 3)
            self.assertEqual(stats["by_subsystem"]["main_agent"]["tokens"], 630)
            self.assertEqual(stats["by_subsystem"]["subagent"]["tokens"], 125)
        finally:
            ledger.close()

    def test_ledger_streaks_peak_longest_and_external_import(self) -> None:
        ledger = UniversalUsageLedger(":memory:")
        try:
            ledger.record_call(
                attempt_id="a1",
                subsystem="main_agent",
                provider_id="openai-codex",
                requested_model="gpt-6.2-sol",
                protocol="codex_responses",
                started_at="2026-12-08T08:00:00+00:00",
                raw_usage={"input_tokens": 1000, "output_tokens": 500},
                run_id="r_day1",
                duration_ms=4200.0,
            )
            ledger.record_call(
                attempt_id="a2",
                subsystem="search_summary",
                provider_id="anthropic",
                requested_model="claude-sonnet-4-5",
                protocol="anthropic_messages",
                started_at="2026-12-09T09:00:00+00:00",
                raw_usage={"input_tokens": 500, "cache_read_input_tokens": 2000, "output_tokens": 500},
                run_id="r_day2",
                duration_ms=9000.0,
            )
            ledger.record_call(
                attempt_id="a3",
                subsystem="compaction",
                provider_id="deepseek",
                requested_model="deepseek-chat",
                protocol="openai_chat",
                started_at="2026-12-10T10:00:00+00:00",
                raw_usage={"prompt_tokens": 600, "completion_tokens": 400},
                run_id="r_day2",
                duration_ms=3000.0,
            )
            # Duplicate attempt_id must be idempotent (ignored)
            inserted_dup, _ = ledger.record_call(
                attempt_id="a3",
                subsystem="compaction",
                provider_id="deepseek",
                started_at="2026-12-10T10:00:00+00:00",
                raw_usage={"prompt_tokens": 600, "completion_tokens": 400},
            )
            self.assertFalse(inserted_dup)

            # External CLI import
            ext_res = ledger.import_external_cli_records(
                "claude_code",
                [
                    {"id": "cc_1", "model": "claude-sonnet-4-5", "started_at": "2026-12-10T11:00:00+00:00", "usage": {"input_tokens": 100, "output_tokens": 50}},
                    {"id": "cc_1", "model": "claude-sonnet-4-5", "started_at": "2026-12-10T11:00:00+00:00", "usage": {"input_tokens": 100, "output_tokens": 50}},
                ],
            )
            self.assertEqual(ext_res["imported"], 1)
            self.assertEqual(ext_res["skipped_duplicate"], 1)

            ref_now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
            stats_all = ledger.aggregate_stats(include_external=True, now=ref_now)
            self.assertEqual(stats_all["lifetime_tokens"], 5650)  # 1500 + 3000 + 1000 + 150
            self.assertEqual(stats_all["peak_daily_tokens"], 3000)
            self.assertEqual(stats_all["peak_daily_date"], "2026-12-09")
            self.assertEqual(stats_all["longest_task_duration_ms"], 12000.0)
            self.assertEqual(stats_all["current_streak_days"], 3)
            self.assertEqual(stats_all["longest_streak_days"], 3)
            self.assertEqual(stats_all["by_source_origin"]["mimi_native"]["tokens"], 5500)
            self.assertEqual(stats_all["by_source_origin"]["external_import"]["tokens"], 150)

            stats_native = ledger.aggregate_stats(include_external=False, now=ref_now)
            self.assertEqual(stats_native["lifetime_tokens"], 5500)
            self.assertEqual(stats_native["total_calls"], 3)
        finally:
            ledger.close()

    def test_unified_server_end_to_end_usage_metering_and_api(self) -> None:
        def mock_transport(_route: ProviderRoute, _body: dict):
            yield ProviderChunk("text_delta", text="Metered reply")
            yield ProviderChunk("usage", usage={"input_tokens": 1240, "output_tokens": 386, "input_tokens_details": {"cached_tokens": 420}})
            yield ProviderChunk("completed", finish_reason="stop")

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            app, cleanup = build_unified_application(
                FRONTEND_DIR,
                state_dir,
                include_enterprise=False,
                codex_auth_path=state_dir / "no-codex.json",
                provider_transport=mock_transport,
                default_route=ProviderRoute(
                    provider_id="openai-codex",
                    protocol="codex_responses",
                    base_url="http://127.0.0.1:0/mock",
                    model_id="gpt-6.2-sol",
                ),
            )
            try:
                st_s, created = app.handle(
                    Request("POST", "/api/features/target_role/sessions", {}, {}, json={"title": "Meter Test"})
                )
                self.assertEqual(st_s, 201, created)
                sid = created["session"]["id"]
                st_chat, chat_res = app.handle(
                    Request("POST", f"/api/features/target_role/sessions/{sid}/chat/stream", {}, {}, json={"message": "Hello"})
                )
                self.assertEqual(st_chat, 200, chat_res)
                chunks = b"".join(chat_res.body if hasattr(chat_res, "body") else chat_res)
                self.assertIn(b"assistant.completed", chunks)

                st_stats, stats_res = app.handle(Request("GET", "/api/features/usage/stats", {}, {}))
                self.assertEqual(st_stats, 200, stats_res)
                self.assertEqual(stats_res["lifetime_tokens"], 1626)
                self.assertEqual(stats_res["by_source_origin"]["mimi_native"]["calls"], 1)

                st_imp, imp = app.handle(
                    Request(
                        "POST",
                        "/api/features/usage/import",
                        {},
                        {},
                        json={
                            "source_tool": "gemini_cli",
                            "records": [
                                {
                                    "id": "gem_1",
                                    "model": "gemini-2.5-pro",
                                    "usage": {"promptTokenCount": 400, "candidatesTokenCount": 100, "totalTokenCount": 500},
                                }
                            ],
                        },
                    )
                )
                self.assertEqual(st_imp, 200, imp)
                self.assertTrue(imp["ok"])
                self.assertEqual(imp["imported"], 1)
                self.assertEqual(imp["stats"]["lifetime_tokens"], 2126)

                st_nat, native_only = app.handle(
                    Request("GET", "/api/features/usage/stats", {"include_external": ["false"]}, {})
                )
                self.assertEqual(st_nat, 200, native_only)
                self.assertEqual(native_only["lifetime_tokens"], 1626)

                st_ia, ia = app.handle(Request("GET", "/api/features/settings_ia", {}, {}))
                self.assertEqual(st_ia, 200, ia)
                self.assertEqual(ia["usage_stats"]["lifetime_tokens"], 2126)
            finally:
                cleanup()


if __name__ == "__main__":
    unittest.main()
