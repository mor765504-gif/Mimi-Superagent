"""Integration Tests for Pi AI SDK (`@earendil-works/pi-ai`) Bridge & Reserved Google AI Ultra Provider."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from runtime.mimi_harness.contracts import AuthorityContext, EffectLevel, EgressScope, ToolDescriptor
from runtime.mimi_harness.effects import ToolExecutor, ToolRegistry
from runtime.mimi_harness.loop import UnifiedAgentLoop
from runtime.mimi_harness.policy import PolicyConfig
from runtime.mimi_harness.privacy.detectors import ExplicitAssetAndRegexDetector
from runtime.mimi_harness.privacy.gateway import PrivacyGateway
from runtime.mimi_harness.providers import (
    PiAiSdkTransport,
    ProviderRoute,
    UnifiedProviderClient,
    build_google_ai_ultra_route,
    build_wire_request,
)


class TestPiSdkBridge(unittest.TestCase):
    def test_google_ai_ultra_route_and_wire_request_shape(self) -> None:
        route = build_google_ai_ultra_route(model_id="gemini-4-hydrogen", reasoning_effort="high")
        url, _hdrs, body = build_wire_request(
            route,
            instructions="System prompt",
            messages=[{"role": "user", "content": "Hello Gemini"}],
        )
        self.assertEqual(url, "pi-ai://google-ai-ultra/gemini-4-hydrogen")
        self.assertEqual(body["provider_id"], "google-ai-ultra")
        self.assertEqual(body["reasoning_effort"], "high")
        self.assertEqual(body["user_agent"], "Mimi/1.0")

    def test_pi_sdk_inspect_reserved_and_configured_google_ultra(self) -> None:
        transport = PiAiSdkTransport()
        if not transport.is_available():
            self.skipTest("@earendil-works/pi-ai not installed under runtime/mimi_harness/pi_bridge")

        # 1. Reserved mode (no MIMI_GOOGLE_CLIENT_ID / SECRET yet)
        info_reserved = transport.inspect()
        self.assertEqual(info_reserved["identity"], {"userAgent": {"custom": "Mimi/1.0"}})
        self.assertTrue(info_reserved["pi_ai_version"].startswith("1."))
        ultra = info_reserved["google_ai_ultra"]
        self.assertTrue(ultra["reserved"])
        self.assertFalse(ultra["enabled"])
        self.assertEqual(ultra["supported_api"], "google-interactions")
        self.assertEqual(ultra["status"], "awaiting_google_oauth_client_approval")
        self.assertIn("gemini-4-hydrogen", ultra["catalog_models"])

        # 2. Activated mode once Mimi's own approved Google Desktop Client creds are supplied
        t_enabled = PiAiSdkTransport(
            google_ultra_client={"clientId": "test-client-id.apps.googleusercontent.com", "clientSecret": "test-secret"}
        )
        info_enabled = t_enabled.inspect()
        self.assertTrue(info_enabled["google_ai_ultra"]["enabled"])
        self.assertIn("google-ai-ultra", info_enabled["registered_providers"])
        self.assertIn("gemini-4-hydrogen", info_enabled["google_ai_ultra"]["catalog_models"])

    def test_pi_sdk_with_unified_loop_privacy_redaction_tool_call_and_cred_store(self) -> None:
        probe = PiAiSdkTransport()
        if not probe.is_available():
            self.skipTest("@earendil-works/pi-ai not installed under runtime/mimi_harness/pi_bridge")

        with tempfile.TemporaryDirectory() as td:
            cred_file = Path(td) / "creds.json"
            privacy = PrivacyGateway(
                detectors=[ExplicitAssetAndRegexDetector(private_assets=("Project-Aurora-2026",))]
            )
            reg = ToolRegistry([
                ToolDescriptor(
                    name="local_ping",
                    summary="Local read-only ping",
                    schema={"type": "object", "properties": {"q": {"type": "string"}}},
                    effect_level=EffectLevel.E0_READ_ONLY,
                    egress_scope=EgressScope.LOCAL_ONLY,
                    handler=lambda args, _au: {"pong": args.get("q")},
                )
            ])
            seen_wire: list[dict] = []
            pi_transport = PiAiSdkTransport(
                credential_store_path=cred_file,
                faux_reply="Confirmed: <<MIMIPII_EMAIL:mock>> safe",
                on_wire_payload=lambda p: seen_wire.append(p),
            )
            client = UnifiedProviderClient(
                stream_transport=pi_transport,
                on_wire_request=lambda _raw, body: seen_wire.append(body),
            )
            loop = UnifiedAgentLoop(
                provider_client=client,
                tool_executor=ToolExecutor(reg, privacy_gateway=privacy),
                privacy_gateway=privacy,
                policy=PolicyConfig(),
            )
            route = ProviderRoute(
                provider_id="faux",
                protocol="pi_sdk",
                base_url="pi-ai://faux",
                model_id="faux-mimi-1",
                api_key="ephemeral-test-key",
                reasoning_effort="medium",
            )
            auth = AuthorityContext("owner", "default", "local", "s-pi", "session:s-pi", 1, grants=frozenset({"read"}))
            outcome = loop.run_turn(
                user_message="Send memo for Project-Aurora-2026 to alice@private-corp.io",
                authority=auth,
                route=route,
            )
            self.assertEqual(outcome.status, "completed")
            wire_str = json.dumps(seen_wire, ensure_ascii=False)
            self.assertNotIn("alice@private-corp.io", wire_str)
            self.assertNotIn("Project-Aurora-2026", wire_str)
            self.assertIn("<<MIMIPII_EMAIL:", wire_str)
            self.assertTrue(cred_file.is_file())
            self.assertEqual(cred_file.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
