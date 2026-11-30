"""Tests for NS01-NS03: Canonical 277-record Service Registry, Channel Separation, MGRS G09 & Level-0 API."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from deploy.mimi_cli import capabilities
from deploy.mimi_cli.level0_api import (
    BudgetExceededError,
    IdempotencyConflictError,
    Level0APIService,
    ServiceScopeDeniedError,
    SessionAccessDeniedError,
    format_sse_frame,
)
from deploy.mimi_cli.native_service_registry import (
    CANDIDATE_SERVICE_RECORDS,
    ChannelHistoryAccessDenied,
    ChannelRegistry,
    DISPOSITION_CATEGORIES,
    GrantExhaustedError,
    GrantExpiredError,
    GrantIsolationError,
    GrantManager,
    GrantRequiredError,
    GrantRevokedError,
    GrantScopeError,
    InvalidActionParamsError,
    NativeServiceRegistry,
    PROVENANCES,
    ServiceExcludedError,
    UnsupportedServiceActionError,
    export_277_service_disposition,
    probe_local_or_anonymous_services,
    write_277_services_disposition_receipt,
)


class FakeClock:
    def __init__(self, start: datetime | None = None):
        self.now = start or datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class NS01CanonicalRegistryTests(unittest.TestCase):
    def test_indexes_exact_277_records_matching_candidates_doc_and_provenance(self):
        self.assertEqual(len(CANDIDATE_SERVICE_RECORDS), 277)
        registry = NativeServiceRegistry()
        summary = registry.summary()
        self.assertEqual(summary["total_records"], 277)
        self.assertEqual(summary["by_tier"]["A"], 42)
        self.assertEqual(summary["by_tier"]["B"], 25)
        self.assertEqual(summary["by_tier"]["C"], 23)
        self.assertEqual(summary["by_tier"]["D"], 5)
        self.assertEqual(summary["by_tier"]["E"], 162)
        self.assertEqual(summary["by_tier"]["EXCLUDED"], 20)
        for rec in registry.list_records():
            self.assertIn(rec["provenance"], PROVENANCES)
            # No static record may start READY without runtime probe + readback
            self.assertNotEqual(rec["availability"], "READY")

        # Cross-check exact count against NATIVE_SERVICE_CANDIDATES.md
        md_path = (
            Path(__file__).resolve().parents[3]
            / "docs"
            / "plans"
            / "2026-11-28-v18-ios-testflight-motion"
            / "NATIVE_SERVICE_CANDIDATES.md"
        )
        if md_path.is_file():
            names_in_md = set()
            section = None
            for line in md_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("## "):
                    section = line[3:].strip()
                    continue
                if (
                    not line.startswith("|")
                    or line.startswith("|---")
                    or line.startswith("| 服务 ")
                    or line.startswith("| 名称 ")
                    or line.startswith("| 角色 ")
                    or section in ("统计", "渠道注册表")
                ):
                    continue
                raw = line.strip("|").split("|")[0].strip()
                m = re.match(r"^\[([^\]]+)\]\(", raw)
                names_in_md.add(m.group(1) if m else raw)
            self.assertEqual(len(names_in_md), 277)
            self.assertEqual({r["name"] for r in CANDIDATE_SERVICE_RECORDS}, names_in_md)

    def test_channel_registry_separation_and_private_history_forbidden(self):
        channels = ChannelRegistry()
        channel_only = channels.list_channels(role="channel_only")
        self.assertEqual(
            {c["name"] for c in channel_only},
            {"微信", "QQ", "Telegram", "WhatsApp", "LINE", "Discord"},
        )
        for cid in ("wechat", "qq", "telegram", "whatsapp", "line", "discord"):
            self.assertTrue(channels.is_channel_only(cid))
            with self.assertRaises(ChannelHistoryAccessDenied):
                channels.read_private_history(cid)
            with self.assertRaises(ChannelHistoryAccessDenied):
                channels.simulate_private_social_action(cid)

        delivery = channels.deliver_delegation("wechat", principal="user-1", message="回执：已完成", receipt_ref="r-1")
        self.assertEqual(delivery["status"], "QUEUED_CHANNEL_DELIVERY")
        self.assertFalse(delivery["private_history_accessed"])

        # Org channels exist as optional org channel & service without leaking private history
        org_channels = {c["channel_id"] for c in channels.list_channels(role="optional_org_channel_and_service")}
        self.assertTrue({"wecom", "feishu", "dingtalk", "slack"}.issubset(org_channels))

    def test_hard_exclusions_for_private_social_and_financial_trading(self):
        registry = NativeServiceRegistry()
        for name in ("QQ空间", "探探", "陌陌", "中国工商银行", "招商银行", "掌上生活", "支付宝", "腾讯理财通"):
            rec = registry.get_record(name)
            self.assertTrue(rec["excluded"])
            self.assertEqual(rec["provenance"], "excluded")
            self.assertEqual(rec["availability"], "EXCLUDED")
            with self.assertRaises(ServiceExcludedError):
                registry.set_orthogonal_state(name, enabled=True, probe_state="PROBED_OK", readback_state="READBACK_OK")
            with self.assertRaises(ServiceExcludedError):
                registry.create_grant("user-1", name, ["*"])
            with self.assertRaises(ServiceExcludedError):
                registry.execute_action(name, "anything", {}, principal="user-1", grant_id="fake")

        # channel_only entries in service registry cannot be executed as services
        for name in ("微信", "QQ"):
            with self.assertRaises(ChannelHistoryAccessDenied):
                registry.execute_action(name, "read_history", {}, principal="user-1", grant_id="fake")

    def test_orthogonal_states_and_unverified_never_ready_via_capabilities_facade(self):
        registry = capabilities.get_native_service_registry()
        # Setting auth=AUTHORIZED alone WITHOUT probe + readback + official_mcp_verified keeps UNVERIFIED
        registry.set_credential("user-1", "zhihu", "cred-ref-zhihu-1")
        rec = registry.get_record("zhihu")
        self.assertEqual(rec["states"]["auth_state"], "AUTHORIZED")
        self.assertEqual(rec["states"]["probe_state"], "NOT_PROBED")
        self.assertEqual(rec["states"]["readback_state"], "NOT_VERIFIED")
        self.assertEqual(rec["availability"], "UNVERIFIED")
        self.assertFalse(registry.is_ready("zhihu"))

        # Even probe=PROBED_OK without readback=READBACK_OK + official_mcp_verified=True stays UNVERIFIED
        registry.set_orthogonal_state("zhihu", probe_state="PROBED_OK")
        self.assertFalse(registry.is_ready("zhihu"))
        registry.set_orthogonal_state("zhihu", readback_state="READBACK_OK", official_mcp_verified=True)
        self.assertTrue(registry.is_ready("zhihu"))

        # Direct capabilities facade invariant check
        self.assertEqual(
            capabilities.resolve_native_service_availability(
                enabled=True,
                excluded=False,
                channel_only=False,
                provenance="official_mcp",
                official_mcp_verified=False,
                auth_state="AUTHORIZED",
                probe_state="PROBED_OK",
                readback_state="READBACK_OK",
            ),
            "UNVERIFIED",
        )


class NS02VerticalPathsAndGrantTests(unittest.TestCase):
    def test_mgrs_g09_discovery_allowed_without_grant_execution_denied_without_grant(self):
        clock = FakeClock()
        registry = NativeServiceRegistry(clock=clock)

        # Discovery allowed without any grant
        disc = registry.discover_tools("zhihu", principal="user-a")
        self.assertFalse(disc["excluded"])
        self.assertEqual(disc["provenance"], "official_mcp")
        self.assertTrue(disc["is_official"])
        self.assertEqual({t["action"] for t in disc["tools"]}, {"search_site", "search_web", "hot_list", "direct_answer"})

        # Execution denied without grant (MGRS G09)
        with self.assertRaises(GrantRequiredError):
            registry.execute_action("zhihu", "search_site", {"query": "MCP"}, principal="user-a", grant_id=None)

    def test_grant_lifecycle_reuse_revoke_expire_and_cross_user_isolation(self):
        clock = FakeClock()
        grants = GrantManager(clock=clock)
        registry = NativeServiceRegistry(grant_manager=grants, clock=clock)

        grant = registry.create_grant(
            "user-a",
            "shopify_shop",
            ["search_catalog", "product_details"],
            ttl_seconds=120,
            max_uses=3,
            reusable=True,
        )
        adapter = lambda **kw: {"items": [{"id": "p1", "title": "Desk Lamp"}], "source": "Shopify Shop", "url": "https://shop.app/p/1"}

        # First + second reuse succeed
        r1 = registry.execute_action("shopify_shop", "search_catalog", {"query": "lamp"}, principal="user-a", grant_id=grant.grant_id, adapter=adapter)
        r2 = registry.execute_action("shopify_shop", "product_details", {"product_id": "p1"}, principal="user-a", grant_id=grant.grant_id, adapter=adapter)
        self.assertEqual(r1.status, "OK")
        self.assertEqual(r2.status, "OK")
        self.assertEqual(grant.use_count, 2)

        # Scope violation rejected
        with self.assertRaises(GrantScopeError):
            registry.execute_action("shopify_shop", "cart_manage", {"action": "add"}, principal="user-a", grant_id=grant.grant_id, adapter=adapter)

        # Cross-user isolation: user-b cannot use user-a's grant
        with self.assertRaises(GrantIsolationError):
            registry.execute_action("shopify_shop", "search_catalog", {"query": "lamp"}, principal="user-b", grant_id=grant.grant_id, adapter=adapter)

        # Exhausted on 4th call (max_uses=3)
        registry.execute_action("shopify_shop", "search_catalog", {"query": "lamp2"}, principal="user-a", grant_id=grant.grant_id, adapter=adapter)
        with self.assertRaises(GrantExhaustedError):
            registry.execute_action("shopify_shop", "search_catalog", {"query": "lamp3"}, principal="user-a", grant_id=grant.grant_id, adapter=adapter)

        # Expiry check
        exp_grant = registry.create_grant("user-a", "shopify_shop", ["search_catalog"], ttl_seconds=60)
        clock.advance(61)
        with self.assertRaises(GrantExpiredError):
            registry.execute_action("shopify_shop", "search_catalog", {"query": "lamp"}, principal="user-a", grant_id=exp_grant.grant_id, adapter=adapter)

        # Revocation check
        rev_grant = registry.create_grant("user-a", "shopify_shop", ["search_catalog"], ttl_seconds=600)
        grants.revoke_grant(rev_grant.grant_id, principal="user-a")
        with self.assertRaises(GrantRevokedError):
            registry.execute_action("shopify_shop", "search_catalog", {"query": "lamp"}, principal="user-a", grant_id=rev_grant.grant_id, adapter=adapter)

    def test_vertical_paths_honest_wait_auth_and_third_party_boundaries(self):
        registry = NativeServiceRegistry()

        # Zhihu without live credentials returns honest WAIT_AUTH (never fabricates answers)
        zh_grant = registry.create_grant("user-1", "zhihu", ["search_site", "hot_list", "direct_answer"])
        res = registry.execute_action("zhihu", "search_site", {"query": "v18"}, principal="user-1", grant_id=zh_grant.grant_id)
        self.assertEqual(res.status, "WAIT_AUTH")
        self.assertEqual(res.auth_state, "WAIT_AUTH")
        self.assertIsNone(res.data)
        self.assertIn("zhihu", res.manual_fallback_url)

        # With credential + adapter, Zhihu succeeds with official provenance
        registry.set_credential("user-1", "zhihu", "cred-zhihu-ref")
        ok = registry.execute_action(
            "zhihu",
            "direct_answer",
            {"query": "MCP"},
            principal="user-1",
            grant_id=zh_grant.grant_id,
            adapter=lambda **kw: {"answer": "Model Context Protocol", "source": "知乎直答", "url": "https://zhihu.com/question/1"},
        )
        self.assertEqual(ok.status, "OK")
        self.assertTrue(ok.is_official)
        self.assertEqual(ok.provenance, "official_mcp")
        self.assertEqual(ok.source, "知乎直答")

        # Missing required param fails schema validation
        with self.assertRaises(InvalidActionParamsError):
            registry.execute_action("zhihu", "search_site", {}, principal="user-1", grant_id=zh_grant.grant_id)

        # 1688 search unauthenticated allowed with grant; order_read without auth -> WAIT_AUTH
        g1688 = registry.create_grant("user-1", "alibaba_1688", ["search_products", "order_read"])
        r1688 = registry.execute_action(
            "alibaba_1688",
            "search_products",
            {"query": "keyboard"},
            principal="user-1",
            grant_id=g1688.grant_id,
            adapter=lambda **kw: {"items": [{"title": "Mechanical Keyboard"}], "source": "1688"},
        )
        self.assertEqual(r1688.status, "OK")
        o1688 = registry.execute_action("alibaba_1688", "order_read", {}, principal="user-1", grant_id=g1688.grant_id)
        self.assertEqual(o1688.status, "WAIT_AUTH")

        # Feishu unsupported actions (direct_doc_edit) & 12306 third-party boundaries
        feishu_g = registry.create_grant("user-1", "feishu", ["list_messages", "direct_doc_edit"])
        with self.assertRaises(UnsupportedServiceActionError):
            registry.execute_action("feishu", "direct_doc_edit", {}, principal="user-1", grant_id=feishu_g.grant_id)

        g12306 = registry.create_grant("user-1", "train_12306", ["query_tickets", "purchase_ticket"])
        r12306 = registry.execute_action(
            "train_12306",
            "query_tickets",
            {"from_station": "北京", "to_station": "上海", "date": "2026-12-01"},
            principal="user-1",
            grant_id=g12306.grant_id,
            adapter=lambda **kw: {"trains": ["G1"], "source": "12306-mcp"},
        )
        self.assertEqual(r12306.status, "OK")
        self.assertFalse(r12306.is_official)
        self.assertEqual(r12306.provenance, "community_mcp")
        with self.assertRaises(UnsupportedServiceActionError):
            registry.execute_action("train_12306", "purchase_ticket", {}, principal="user-1", grant_id=g12306.grant_id)

        # Verify remaining vertical contracts exist (tencent_docs, github, amap, google_maps)
        for sid in ("tencent_docs", "github", "amap", "google_maps"):
            d = registry.discover_tools(sid)
            self.assertTrue(len(d["tools"]) >= 3, sid)


class NS03Level0APITests(unittest.TestCase):
    def test_session_task_sse_idempotency_grant_scope_and_metering(self):
        clock = FakeClock()
        registry = NativeServiceRegistry(clock=clock)
        api = Level0APIService(registry, clock=clock)

        sess = api.create_session(
            "owner-1",
            client_mode="hosted_api",
            budget_usd=1.0,
            allowed_services=["zhihu", "github"],
        )
        sid = sess["session_id"]

        # Cross-user access denied
        with self.assertRaises(SessionAccessDeniedError):
            api.resume_session(sid, principal="other-user")

        # Out-of-scope service denied
        with self.assertRaises(ServiceScopeDeniedError):
            api.create_task(sid, principal="owner-1", service_id="amap", action="search_poi", discover_only=True)

        # Discover-only allowed without grant (G09)
        t_disc = api.create_task(
            sid,
            principal="owner-1",
            service_id="zhihu",
            discover_only=True,
            idempotency_key="idem-disc-1",
        )
        self.assertEqual(t_disc["status"], "completed")
        self.assertFalse(t_disc["idempotent_replay"])

        # Idempotent replay returns same task without duplicating SSE events
        t_disc_replay = api.create_task(
            sid,
            principal="owner-1",
            service_id="zhihu",
            discover_only=True,
            idempotency_key="idem-disc-1",
        )
        self.assertTrue(t_disc_replay["idempotent_replay"])
        self.assertEqual(t_disc_replay["task_id"], t_disc["task_id"])

        # Same idempotency_key with different payload raises 409 conflict
        with self.assertRaises(IdempotencyConflictError):
            api.create_task(
                sid,
                principal="owner-1",
                service_id="github",
                discover_only=True,
                idempotency_key="idem-disc-1",
            )

        # Execution with grant, credentials, adapter, and metering
        grant = registry.create_grant("owner-1", "github", ["search_repos"])
        registry.set_credential("owner-1", "github", "pat-ref-1")
        calls = []

        def gh_adapter(**kw):
            calls.append(kw)
            return {"repos": ["mimi/core"], "source": "GitHub", "url": "https://github.com/mimi/core", "api_key": "ghp_supersecret12345678901234"}

        t_exec = api.create_task(
            sid,
            principal="owner-1",
            service_id="github",
            action="search_repos",
            params={"query": "mimi"},
            grant_id=grant.grant_id,
            idempotency_key="idem-gh-1",
            adapter=gh_adapter,
            usage={"prompt_tokens": 1000, "completion_tokens": 250, "cost_usd": 0.25, "billing_mode": "hosted_api"},
        )
        self.assertEqual(t_exec["status"], "completed")
        self.assertEqual(len(calls), 1)

        # Replay does not re-call adapter or double charge
        t_exec_replay = api.create_task(
            sid,
            principal="owner-1",
            service_id="github",
            action="search_repos",
            params={"query": "mimi"},
            grant_id=grant.grant_id,
            idempotency_key="idem-gh-1",
            adapter=gh_adapter,
            usage={"prompt_tokens": 1000, "completion_tokens": 250, "cost_usd": 0.25, "billing_mode": "hosted_api"},
        )
        self.assertTrue(t_exec_replay["idempotent_replay"])
        self.assertEqual(len(calls), 1)

        meter = api.get_metering_summary(sid, principal="owner-1")
        self.assertAlmostEqual(meter["spent_usd"], 0.25, places=6)
        self.assertEqual(meter["total_tokens"], 1250)

        # SSE stream framing & secret redaction check
        frames = list(api.stream_events(sid, principal="owner-1", after_seq=0))
        self.assertTrue(len(frames) >= 5)
        joined = "".join(frames)
        self.assertIn("event: session.created\n", joined)
        self.assertIn("event: task.completed\n", joined)
        self.assertIn("event: metering.recorded\n", joined)
        self.assertNotIn("ghp_supersecret", joined)
        self.assertIn("[REDACTED]", joined)

        # Verify each SSE frame parses cleanly
        for frame in frames:
            lines = frame.strip().splitlines()
            self.assertTrue(lines[0].startswith("id: "))
            self.assertTrue(lines[1].startswith("event: "))
            self.assertTrue(lines[2].startswith("data: "))
            parsed = json.loads(lines[2][6:])
            self.assertEqual(parsed["session_id"], sid)

        # Cross-device resume from seq
        resumed = api.resume_session(sid, principal="owner-1", after_seq=2)
        self.assertTrue(all(e["seq"] > 2 for e in resumed["events"]))

        # Budget enforcement blocks exceeding budget
        with self.assertRaises(BudgetExceededError):
            api.record_usage(sid, "extra-task", principal="owner-1", cost_usd=0.90, billing_mode="hosted_api")


class RC02ClosureDenominatorAndProbeTests(unittest.TestCase):
    def test_277_service_disposition_embeds_candidate_sha_provenance_entry_and_scope(self):
        repo_root = Path(__file__).resolve().parents[3]
        expected_sha = subprocess.check_output(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()
        disp = export_277_service_disposition(repo_root=repo_root)
        self.assertEqual(disp["candidate_sha"], expected_sha)
        self.assertEqual(disp["repo_head"], expected_sha)
        self.assertEqual(disp["total"], 277)
        self.assertEqual(disp["expected_total"], 277)
        self.assertEqual(disp["omitted_candidates"], [])
        self.assertEqual(set(disp["counts"].keys()), set(DISPOSITION_CATEGORIES))
        self.assertEqual(sum(disp["counts"].values()), 277)
        self.assertEqual(sum(disp["provenance_counts"].values()), 277)
        self.assertEqual(len(disp["records"]), 277)

        for entry in disp["records"]:
            self.assertIn(entry["provenance"], PROVENANCES)
            self.assertIn("is_official", entry)
            self.assertIn("official_entry", entry)
            self.assertIn("scope", entry)
            self.assertIn("disposition", entry)
            if entry["tier"] in ("A", "B", "C", "D"):
                self.assertTrue(entry["official_entry"], f"Missing official_entry for {entry['service_id']}")
                self.assertTrue(entry["scope"], f"Missing scope for {entry['service_id']}")

    def test_probe_local_or_anonymous_services_readback_and_rc02_receipt_writer(self):
        repo_root = Path(__file__).resolve().parents[3]
        expected_sha = subprocess.check_output(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            text=True,
        ).strip()

        registry = NativeServiceRegistry()
        probe = probe_local_or_anonymous_services(
            registry,
            principal="host-verify",
            repo_root=repo_root,
            check_remote_entries=False,
        )
        self.assertEqual(probe["candidate_sha"], expected_sha)
        self.assertEqual(probe["fabricated_tokens"], 0)
        self.assertEqual(probe["local_tools"]["git"]["status"], "OK")
        self.assertEqual(probe["local_tools"]["git"]["readback_state"], "READBACK_OK")
        self.assertEqual(probe["local_tools"]["git"]["repo_head"], expected_sha)

        self.assertEqual(set(probe["anonymous_services"]), {"alibaba_1688", "shopify_shop", "train_12306"})
        for sid in ("alibaba_1688", "shopify_shop", "train_12306"):
            res = probe["results"][sid]
            self.assertTrue(res["discovery_verified"])
            self.assertTrue(res["g09_grant_enforced"])
            self.assertFalse(res["live_adapter_bound"])
            self.assertEqual(res["unauthenticated_invocation_status"], "UNVERIFIED")
            self.assertEqual(res["readback_state"], "READBACK_OK")

        # Zero inflation for unauthenticated SaaS services
        self.assertIn("zhihu", probe["wait_auth_services"])
        self.assertEqual(probe["results"]["zhihu"]["status"], "WAIT_AUTH")
        self.assertFalse(probe["results"]["zhihu"]["fabricated_token"])

        with tempfile.TemporaryDirectory() as td:
            receipt_path = Path(td) / "v18_rc02_277_services_disposition.json"
            doc = write_277_services_disposition_receipt(
                receipt_path,
                repo_root=repo_root,
                check_remote_entries=False,
            )
            self.assertTrue(receipt_path.is_file())
            loaded = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema"], "v18-rc02-277-services/1")
            self.assertEqual(loaded["candidate_sha"], expected_sha)
            self.assertEqual(loaded["total_candidates"], 277)
            self.assertEqual(loaded["omitted_candidates"], [])
            self.assertEqual(len(loaded["records"]), 277)
            self.assertEqual(doc["counts"], loaded["counts"])


if __name__ == "__main__":
    unittest.main()
