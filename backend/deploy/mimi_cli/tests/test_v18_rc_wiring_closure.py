"""RC02/RC04/RC05/RC06 Closure Tests: Persistence, Fail-Closed Auth/Sign, Authority Bridge, 277 Disposition, Rollback & Proof."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = ROOT / "core"
PLUGINS_DIR = ROOT / "deploy" / "hermes" / "plugins"
for _p in (str(ROOT), str(CORE_DIR), str(PLUGINS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from adapters.plugin_gateway.security.authority_adapter import HostAuthorityAdapter
from assisthub_core.tools.authority import HostAuthority, HostIdentity
from deploy.mimi_cli.cloud_onboarding import (
    CloudOnboardingError,
    CloudOnboardingManager,
    HostImportSpec,
)
from deploy.mimi_cli.level0_api import (
    BudgetExceededError,
    IdempotencyConflictError,
    Level0APIService,
)
from deploy.mimi_cli.mimi_collaboration_features import (
    WorkshopCollaborationError,
    WorkshopCollaborationHub,
)
from deploy.mimi_cli.native_service_registry import (
    DISPOSITION_CATEGORIES,
    ExecutionResult,
    GrantRevokedError,
    NativeServiceRegistry,
    bridge_authority_adapter,
    export_277_service_disposition,
    probe_local_or_anonymous_services,
)
from deploy.mimi_cli.payment_sandbox import (
    AckLostError,
    DoubleChargePreventedError,
    PaymentSandboxService,
    contains_sensitive_payment_fields,
    sanitize_payment_history_and_stream,
    sign_commerce_block,
    verify_commerce_block_signature,
)


class _FakeClock:
    def __init__(self, start: datetime | None = None):
        self.now = start or datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def _cp(rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)


def _write_known_hosts(path: Path, host: str, key_label: str = "ssh-ed25519") -> str:
    blob = hashlib.sha256(f"{host}:{key_label}".encode("utf-8")).digest()
    b64_blob = base64.b64encode(blob).decode("ascii")
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
    path.write_text(f"{host} {key_label} {b64_blob}\n", encoding="utf-8")
    return fp


class RC05Level0PersistenceAndHonestyTests(unittest.TestCase):
    def test_cold_restart_recovery_wal_0600_and_non_completed_unverified_unknown(self):
        clock = _FakeClock()
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "level0_state.sqlite3"
            reg1 = NativeServiceRegistry(clock=clock)
            api1 = Level0APIService(reg1, clock=clock, state_db_path=db_path)

            # Verify 0o600 permissions and WAL mode
            self.assertEqual(stat.S_IMODE(db_path.stat().st_mode), 0o600)
            with sqlite3.connect(str(db_path)) as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                self.assertEqual(str(mode).lower(), "wal")

            sess = api1.create_session(
                "owner-1",
                client_mode="hosted_api",
                budget_usd=1.0,
                allowed_services=["github", "shopify_shop"],
            )
            sid = sess["session_id"]

            # Executed task with secret in adapter output + usage metering
            g_gh = reg1.create_grant("owner-1", "github", ["search_repos"])
            reg1.set_credential("owner-1", "github", "pat-ref-1")
            adapter_calls: list[dict] = []

            def gh_adapter(**kw):
                adapter_calls.append(kw)
                return {
                    "repos": ["assisthub/v18"],
                    "source": "GitHub",
                    "api_key": "ghp_secret_value_should_redact_1234",
                }

            t_ok = api1.create_task(
                sid,
                principal="owner-1",
                service_id="github",
                action="search_repos",
                params={"query": "v18"},
                grant_id=g_gh.grant_id,
                idempotency_key="idem-gh-1",
                adapter=gh_adapter,
                usage={"prompt_tokens": 400, "completion_tokens": 100, "cost_usd": 0.4, "billing_mode": "hosted_api"},
            )
            self.assertEqual(t_ok["status"], "completed")

            # UNVERIFIED execution (no adapter bound) MUST NOT transition to completed
            g_shop = reg1.create_grant("owner-1", "shopify_shop", ["search_catalog"])
            t_unverified = api1.create_task(
                sid,
                principal="owner-1",
                service_id="shopify_shop",
                action="search_catalog",
                params={"query": "desk"},
                grant_id=g_shop.grant_id,
                idempotency_key="idem-unv-1",
            )
            self.assertEqual(t_unverified["status"], "unverified")
            self.assertNotEqual(t_unverified["status"], "completed")

            # UNKNOWN execution MUST NOT transition to completed
            class _UnknownRegistry(NativeServiceRegistry):
                def execute_action(self, *args, **kwargs):
                    return ExecutionResult(
                        status="UNKNOWN",
                        service_id="shopify_shop",
                        action="search_catalog",
                        provenance="official_mcp",
                        is_official=True,
                        auth_state="NOT_REQUIRED",
                        probe_state="PROBE_FAILED",
                        readback_state="NOT_VERIFIED",
                        reason="ack_timeout",
                    )

            reg_unk = _UnknownRegistry(clock=clock)
            api_unk = Level0APIService(reg_unk, clock=clock, state_db_path=db_path)
            t_unknown = api_unk.create_task(
                sid,
                principal="owner-1",
                service_id="shopify_shop",
                action="search_catalog",
                params={"query": "lamp"},
                idempotency_key="idem-unk-1",
            )
            self.assertEqual(t_unknown["status"], "unknown")
            self.assertNotEqual(t_unknown["status"], "completed")

            api1.close()
            api_unk.close()

            # Cold restart with a brand new Level0APIService instance reading state_db_path
            reg2 = NativeServiceRegistry(clock=clock)
            api2 = Level0APIService(reg2, clock=clock, state_db_path=db_path)
            try:
                resumed = api2.resume_session(sid, principal="owner-1", after_seq=0)
                self.assertEqual(resumed["session"]["session_id"], sid)
                self.assertAlmostEqual(resumed["session"]["spent_usd"], 0.4, places=6)
                by_id = {t["task_id"]: t for t in resumed["tasks"]}
                self.assertEqual(by_id[t_ok["task_id"]]["status"], "completed")
                self.assertEqual(by_id[t_unverified["task_id"]]["status"], "unverified")
                self.assertEqual(by_id[t_unknown["task_id"]]["status"], "unknown")

                # SSE event log recovered, redacted, and never emitted task.completed for unverified/unknown
                frames = list(api2.stream_events(sid, principal="owner-1", after_seq=0))
                joined = "".join(frames)
                self.assertNotIn("ghp_secret_value_should_redact_1234", joined)
                self.assertIn("event: task.unverified\n", joined)
                self.assertIn("event: task.unknown\n", joined)
                completed_task_ids = []
                for ev in resumed["events"]:
                    if ev["event_type"] == "task.completed":
                        completed_task_ids.append(ev["payload"]["task_id"])
                self.assertEqual(completed_task_ids, [t_ok["task_id"]])

                # Idempotency survives restart without re-calling adapter or double-charging
                replay = api2.create_task(
                    sid,
                    principal="owner-1",
                    service_id="github",
                    action="search_repos",
                    params={"query": "v18"},
                    grant_id=g_gh.grant_id,
                    idempotency_key="idem-gh-1",
                    adapter=gh_adapter,
                )
                self.assertTrue(replay["idempotent_replay"])
                self.assertEqual(replay["task_id"], t_ok["task_id"])
                self.assertEqual(len(adapter_calls), 1)

                with self.assertRaises(IdempotencyConflictError):
                    api2.create_task(
                        sid,
                        principal="owner-1",
                        service_id="github",
                        action="search_repos",
                        params={"query": "different-query"},
                        idempotency_key="idem-gh-1",
                    )

                meter = api2.get_metering_summary(sid, principal="owner-1")
                self.assertAlmostEqual(meter["spent_usd"], 0.4, places=6)
                self.assertEqual(meter["total_tokens"], 500)
                with self.assertRaises(BudgetExceededError):
                    api2.record_usage(sid, "over-budget", principal="owner-1", cost_usd=0.65, billing_mode="hosted_api")
            finally:
                api2.close()


class RC06PaymentVerificationAndSanitizationTests(unittest.TestCase):
    def test_production_signature_verification_fails_closed_without_verifier_or_secret(self):
        block = sign_commerce_block(
            {
                "type": "CheckoutSummary",
                "order_ref": "ord-1",
                "amount_minor": 1999,
                "currency": "USD",
                "merchant_name": "KeyShop",
            },
            secret_key="prod-secret-key",
        )
        # Valid 64-char hex format MUST NOT verify when secret_key & verifier are missing/empty!
        self.assertFalse(verify_commerce_block_signature(block, secret_key=None, require_verifier=True))
        self.assertFalse(verify_commerce_block_signature(block, secret_key="", require_verifier=True))
        self.assertFalse(verify_commerce_block_signature(block, secret_key="   ", require_verifier=True))
        self.assertFalse(verify_commerce_block_signature(block, secret_key=None, require_verifier=False))

        forged_hex_block = {
            "type": "CheckoutSummary",
            "order_ref": "ord-1",
            "amount_minor": 1,
            "currency": "USD",
            "merchant_name": "KeyShop",
            "signature_alg": "hmac-sha256",
            "host_signature": "a" * 64,
        }
        self.assertFalse(verify_commerce_block_signature(forged_hex_block, require_verifier=True))
        self.assertFalse(verify_commerce_block_signature(forged_hex_block, secret_key="prod-secret-key", require_verifier=True))

        # Succeeds only with real matching key or verifier callback returning True
        self.assertTrue(verify_commerce_block_signature(block, secret_key="prod-secret-key", require_verifier=True))
        self.assertTrue(verify_commerce_block_signature(block, verifier=lambda b: b["order_ref"] == "ord-1", require_verifier=True))
        self.assertFalse(verify_commerce_block_signature(block, verifier=lambda _b: False, require_verifier=True))

    def test_sanitize_payment_history_and_stream_strips_split_pan_cvv_pin_secrets(self):
        stream_chunks = [
            "data: {\"delta\": \"Paying with card 4111-1111-\"}\n\n",
            "1111-1111 ",
            "and cvv=889 pin=4321 sk_live_secretkey12345678",
            "id: 2\nevent: msg\ndata: {\"pan\":\"5500000000000004\",\"cvv\":\"999\",\"order_ref\":\"ord-safe\"}\n\n",
            {"choices": [{"delta": {"content": "pay_password=topsecret123", "token": "tok-leak"}}]},
        ]
        # Also test split PAN directly across adjacent plain string chunks
        split_stream = ["card 41111111", "11111111 done, cvv: 741"]
        history_entries = [
            {"role": "user", "content": "my card_number=4111-1111-1111-1111 cvv=321 pin=1234"},
            {"role": "assistant", "content": "ok", "secret": "client-secret-abc", "order_ref": "ord-safe"},
        ]

        res_split = sanitize_payment_history_and_stream(split_stream, history_entries)
        self.assertFalse(res_split["contains_sensitive_remaining"])
        joined_split = "".join(res_split["stream_chunks"])
        self.assertNotIn("4111111111111111", joined_split)
        self.assertNotIn("741", joined_split)

        res = sanitize_payment_history_and_stream(stream_chunks, history_entries)
        self.assertFalse(res["contains_sensitive_remaining"])
        self.assertFalse(contains_sensitive_payment_fields(res["stream_chunks"][:4]))
        self.assertEqual(res["stream_chunks"][4]["choices"][0]["delta"]["token"], "[REDACTED]")
        self.assertEqual(res["history_entries"][1]["secret"], "[REDACTED]")
        self.assertEqual(res["model_inputs"][1]["secret"], "[REDACTED]")

        serialized = json.dumps(res)
        for leak in ("5500000000000004", "889", "999", "4321", "1234", "sk_live_secretkey12345678", "topsecret123", "tok-leak", "client-secret-abc"):
            self.assertNotIn(leak, serialized)
        self.assertIn("ord-safe", serialized)

    def test_unknown_state_blocks_confirm_and_recharge_until_reconciled(self):
        clock = _FakeClock()
        svc = PaymentSandboxService(signing_key="test-key-v18", clock=clock)
        order = svc.create_order(
            "user-1",
            merchant_id="m-1",
            merchant_name="Shop",
            items=[{"sku": "s1", "title": "Item", "quantity": 1, "unit_price_minor": 2500}],
            provider="stripe",
        )
        ch, _ = svc.request_user_takeover(order.order_id, principal="user-1")
        apr = svc.confirm_user_takeover(order.order_id, principal="user-1", takeover_nonce=ch.takeover_nonce, actor="user", user_authenticated=True)

        calls = 0

        def timeout_adapter(_req):
            nonlocal calls
            calls += 1
            raise AckLostError("lost_ack")

        res = svc.execute_payment(order.order_id, principal="user-1", approval=apr, idempotency_key="k1", adapter=timeout_adapter)
        self.assertEqual(res["status"], "UNKNOWN")
        self.assertEqual(calls, 1)

        with self.assertRaises(DoubleChargePreventedError):
            svc.execute_payment(order.order_id, principal="user-1", approval=apr, idempotency_key="k1")
        with self.assertRaises(DoubleChargePreventedError):
            svc.execute_payment(order.order_id, principal="user-1", approval=apr, idempotency_key="k2")
        with self.assertRaises(DoubleChargePreventedError):
            svc.confirm_user_takeover(order.order_id, principal="user-1", takeover_nonce=ch.takeover_nonce, actor="user", user_authenticated=True)

        reconciled = svc.reconcile_unknown_payment(order.order_id, principal="user-1", adapter=lambda _o, _e: {"status": "FAILED"})
        self.assertEqual(reconciled["status"], "FAILED")
        self.assertEqual(calls, 1)
        replay = svc.execute_payment(order.order_id, principal="user-1", approval=apr, idempotency_key="k1")
        self.assertEqual(replay["status"], "FAILED")
        self.assertTrue(replay["idempotent_replay"])
        self.assertEqual(calls, 1)


class RC02RegistryBridgeDispositionAndProbeTests(unittest.TestCase):
    def test_bridge_authority_adapter_projects_grants_and_immediate_revocation(self):
        core_auth = HostAuthority()
        identity = HostIdentity(
            principal="owner-1",
            profile="work",
            account="acct-1",
            task_scope="task-1",
            generation=1,
        )
        host_ref = core_auth.register(current=lambda: identity, permits=lambda *_: True)
        adapter = HostAuthorityAdapter(core_auth, admin_permits=lambda *_: True)

        adapter.register_installation(
            installation_id="inst-shop",
            plugin_id="shopify_shop",
            version="1.0.0",
            generation=1,
            enabled=False,
        )
        adapter.enable_plugin(host_ref, installation_id="inst-shop", grant_approved=True)
        cap_grant, _ = adapter.issue_grant(
            host_ref,
            installation_id="inst-shop",
            raw_provider_id="shopify_shop",
            raw_server_id="shopify_shop",
            raw_tool_name="search_catalog",
            scopes=("tool.invoke",),
            grant_approved=True,
        )

        registry = NativeServiceRegistry()
        bridge_res = bridge_authority_adapter(adapter, registry=registry, host_ref=host_ref)
        self.assertTrue(bridge_res["bridged"])
        self.assertIn(cap_grant.grant_id, bridge_res["projected_active_grants"])

        exec_ok = registry.execute_action(
            "shopify_shop",
            "search_catalog",
            {"query": "keyboard"},
            principal="owner-1",
            grant_id=cap_grant.grant_id,
            adapter=lambda **kw: {"items": ["k1"], "source": "Shopify Shop"},
        )
        self.assertEqual(exec_ok.status, "OK")

        # Revoking in HostAuthorityAdapter MUST immediately block execution in NativeServiceRegistry
        adapter.revoke_grant(cap_grant.grant_id, reason="user_revoked")
        with self.assertRaises(GrantRevokedError):
            registry.execute_action(
                "shopify_shop",
                "search_catalog",
                {"query": "keyboard"},
                principal="owner-1",
                grant_id=cap_grant.grant_id,
                adapter=lambda **kw: {"items": ["k1"], "source": "Shopify Shop"},
            )

        # Standalone mode still works when host_authority_adapter is omitted
        standalone = NativeServiceRegistry()
        self.assertFalse(standalone.bridge_authority_adapter(None)["bridged"])
        g_local = standalone.create_grant("owner-1", "shopify_shop", ["search_catalog"])
        r_local = standalone.execute_action(
            "shopify_shop",
            "search_catalog",
            {"query": "mouse"},
            principal="owner-1",
            grant_id=g_local.grant_id,
            adapter=lambda **kw: {"items": ["m1"], "source": "Shopify Shop"},
        )
        self.assertEqual(r_local.status, "OK")

    def test_export_277_service_disposition_sums_to_277_with_zero_omissions(self):
        disp = export_277_service_disposition()
        self.assertEqual(disp["total"], 277)
        self.assertEqual(disp["omitted_candidates"], [])
        self.assertEqual(set(disp["counts"].keys()), set(DISPOSITION_CATEGORIES))
        self.assertEqual(sum(disp["counts"].values()), 277)
        self.assertEqual(len(disp["records"]), 277)

        by_sid = {r["service_id"]: r for r in disp["records"]}
        self.assertEqual(by_sid["alibaba_1688"]["disposition"], "APPLICABLE_LOCAL_OR_ANONYMOUS")
        self.assertEqual(by_sid["shopify_shop"]["disposition"], "APPLICABLE_LOCAL_OR_ANONYMOUS")
        self.assertEqual(by_sid["zhihu"]["disposition"], "APPLICABLE_WAIT_AUTH")
        self.assertEqual(by_sid["wechat"]["disposition"], "CHANNEL_ONLY")
        self.assertEqual(by_sid["icbc"]["disposition"], "HARD_EXCLUDED")
        self.assertEqual(by_sid["aws"]["disposition"], "INVESTIGATION_PENDING")

    def test_probe_local_or_anonymous_services_real_host_and_honest_wait_auth(self):
        registry = NativeServiceRegistry()
        # Real host probe (read-only git --version / gh --version)
        real_probe = registry.probe_local_or_anonymous_services(principal="host-user")
        self.assertEqual(real_probe["fabricated_tokens"], 0)
        self.assertIn("git", real_probe["local_tools"])
        self.assertIn("gh", real_probe["local_tools"])
        self.assertIn("shopify_shop", real_probe["anonymous_services"])
        self.assertIn("zhihu", real_probe["wait_auth_services"])
        self.assertEqual(registry.get_record("zhihu")["states"]["auth_state"], "WAIT_AUTH")
        self.assertFalse(registry.is_ready("zhihu"))

        # Deterministic probe simulating git present + gh unauthenticated -> WAIT_AUTH without fabricating token
        def mock_runner(argv, **_kw):
            if argv[:2] == ["git", "--version"]:
                return _cp(0, "git version 2.45.0\n")
            if argv[:2] == ["gh", "--version"]:
                return _cp(0, "gh version 2.50.0\n")
            if argv[:3] == ["gh", "auth", "status"]:
                return _cp(1, "", "You are not logged into any GitHub hosts.")
            return _cp(1, "")

        det = probe_local_or_anonymous_services(registry, principal="u1", runner=mock_runner)
        self.assertEqual(det["local_tools"]["git"]["status"], "OK")
        self.assertEqual(det["local_tools"]["gh"]["status"], "WAIT_AUTH")
        self.assertFalse(det["local_tools"]["gh"]["authenticated"])
        self.assertFalse(det["local_tools"]["gh"]["fabricated_token"])


class RC05CloudOnboardingHealthAndOwnedRollbackTests(unittest.TestCase):
    def test_health_probe_requires_health_ok_and_rollback_refuses_non_owned_paths(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            kh = root / "known_hosts"
            fp = _write_known_hosts(kh, "byo.local")
            spec = HostImportSpec(
                host="byo.local",
                username="ops",
                known_hosts_path=kh,
                role="byo_server",
                remote_install_dir="~/.mimi-cloud",
            )

            # Reject unsafe root/home install dirs upfront
            bad_spec = HostImportSpec(
                host="byo.local",
                username="ops",
                known_hosts_path=kh,
                role="byo_server",
                remote_install_dir="~",
            )
            mgr_bad = CloudOnboardingManager(state_path=root / "bad.json")
            with self.assertRaises(CloudOnboardingError) as bad_ctx:
                mgr_bad.import_and_install_host(bad_spec, observed_host_key_sha256=fp)
            self.assertEqual(bad_ctx.exception.code, "E_UNSAFE_INSTALL_DIR")

            # Runner where .installed is written, health probe prints MIMI_READY WITHOUT health_ok -> MUST fail closed
            rollback_cmds: list[str] = []

            def fake_health_fail_runner(argv, **_kw):
                if argv[0] == "ssh-keygen" and "-l" in argv:
                    return _cp(0, f"256 {fp} byo.local (ED25519)\n")
                if argv[0] == "ssh-keygen":
                    return _cp(0, kh.read_text(encoding="utf-8"))
                if argv[0] == "ssh":
                    cmd = argv[-1]
                    if 'if [ ! -e "$root" ]' in cmd or "rm -f" in cmd:
                        rollback_cmds.append(cmd)
                        return _cp(0, "")
                    if "health_ok" in cmd or "healthcheck" in cmd:
                        # Even if exit 0 and MIMI_READY present, missing health_ok pid/root must fail closed!
                        return _cp(0, "MIMI_READY\n")
                    if "mkdir -p" in cmd or "mimi-installed/1" in cmd or "mimi-release" in cmd:
                        return _cp(0, "")
                    if "uname -s" in cmd:
                        return _cp(0, "Linux\nx86_64\n")
                return _cp(1, "")

            mgr = CloudOnboardingManager(state_path=root / "co.json", runner=fake_health_fail_runner)
            with self.assertRaises(CloudOnboardingError) as h_ctx:
                mgr.import_and_install_host(
                    spec,
                    observed_host_key_sha256=fp,
                    health_probe_cmd="mimi healthcheck && echo health_ok",
                    require_health_ok=True,
                )
            self.assertEqual(h_ctx.exception.code, "E_REMOTE_HEALTH_FAILED")
            self.assertEqual(len(rollback_cmds), 1)
            self.assertNotIn("rm -rf", rollback_cmds[0])

            snap = mgr.get_state_snapshot()
            job_id, job = next(iter(snap["install_jobs"].items()))
            self.assertEqual(job["state"], "rolled_back")
            self.assertTrue(
                any(
                    p.startswith("~/.mimi-cloud/") and (p.endswith(".service") or p.endswith("/.installed"))
                    for p in job["owned_paths"]
                ),
                f"Expected owned install paths under ~/.mimi-cloud/, got {job['owned_paths']!r}",
            )

            # Attempting to delete a non-owned or parent path via rollback_install_job MUST be refused
            for forbidden in ("~", "/", "~/.mimi-cloud/..", "/Users", "~/.ssh/authorized_keys"):
                with self.assertRaises(CloudOnboardingError) as rb_ctx:
                    mgr.rollback_install_job(spec, job_id, requested_paths=[forbidden])
                self.assertEqual(rb_ctx.exception.code, "E_ROLLBACK_UNOWNED_PATH_FORBIDDEN")

            # Passing strict health_ok pid/provider/root readback succeeds
            def health_ok_runner(argv, **_kw):
                if argv[0] == "ssh":
                    cmd = argv[-1]
                    if ("health_ok" in cmd or "healthcheck" in cmd) and 'if [ ! -e "$root" ]' not in cmd:
                        import re
                        m_job = re.search(r"mimi-cloud/([A-Za-z0-9._-]+)", cmd)
                        jid = m_job.group(1) if m_job else "job"
                        return _cp(0, f"health_ok pid=4242 provider=byo_ssh root=/home/ubuntu/.mimi-cloud/{jid}\n")
                return fake_health_fail_runner(argv)

            mgr_ok = CloudOnboardingManager(state_path=root / "co_ok.json", runner=health_ok_runner)
            res = mgr_ok.import_and_install_host(
                spec,
                observed_host_key_sha256=fp,
                health_probe_cmd="mimi healthcheck && echo health_ok",
                require_health_ok=True,
            )
            self.assertEqual(res["status"], "ready")
            self.assertTrue(res["health_verified"])


class RC04CollaborationReceiptProofTests(unittest.TestCase):
    def test_mark_consumed_and_accepted_verify_receipt_proof_and_payload_sha256(self):
        auth = {
            "authenticated": True,
            "principal": "owner",
            "profile": "work",
            "allowed_seats": ["seat-a", "seat-b"],
        }
        hub = WorkshopCollaborationHub()
        hub.register_group(auth, group_id="g1", session_id="s1", members=["seat-a", "seat-b"])
        hub.register_grant(auth, grant_id="gr-1", allowed_groups=["g1"], allowed_sessions=["s1", "s2"])
        ho = hub.send_handoff(
            auth,
            source_session_id="s1",
            target_session_id="s2",
            source_group_id="g1",
            target_group_id="g1",
            grant_ref="gr-1",
            revision=1,
            body="Review patch",
        )
        did = ho["delivery_id"]
        expected_sha = ho["envelope"]["envelope_sha256"]
        self.assertEqual(ho["delivery_receipt"]["payload_sha256"], expected_sha)

        # Reject missing proof when require_proof=True
        with self.assertRaises(WorkshopCollaborationError) as e_req:
            hub.mark_consumed(auth, did, request_trace_id="tr-1", request_included=True, step_observed=True, require_proof=True)
        self.assertEqual(e_req.exception.code, "CONSUMPTION_PROOF_REQUIRED")

        # Reject forged / mismatched payload_sha256
        with self.assertRaises(WorkshopCollaborationError) as e_sha:
            hub.mark_consumed(
                auth,
                did,
                request_trace_id="tr-1",
                request_included=True,
                step_observed=True,
                proof={"request_included": True, "step_observed": True, "payload_sha256": "0" * 64},
            )
        self.assertEqual(e_sha.exception.code, "INVALID_CONSUMPTION_PROOF")

        # Reject proof claiming request_included=False or step_observed=False
        with self.assertRaises(WorkshopCollaborationError):
            hub.mark_consumed(
                auth,
                did,
                request_trace_id="tr-1",
                request_included=True,
                step_observed=True,
                proof={"request_included": False, "step_observed": True, "payload_sha256": expected_sha},
            )
        with self.assertRaises(WorkshopCollaborationError):
            hub.mark_consumed(
                auth,
                did,
                request_trace_id="tr-1",
                request_included=True,
                step_observed=True,
                proof={"request_included": True, "step_observed": False, "payload_sha256": expected_sha},
            )
        # Reject bare step_observed=True when request_included=False
        with self.assertRaises(WorkshopCollaborationError):
            hub.mark_consumed(auth, did, request_trace_id="tr-1", request_included=False, step_observed=True)

        # Valid proof succeeds
        consumed = hub.mark_consumed(
            auth,
            did,
            request_trace_id="tr-1",
            request_included=True,
            step_observed=True,
            proof={"request_included": True, "step_observed": True, "payload_sha256": expected_sha},
            require_proof=True,
        )
        self.assertEqual(consumed["stage"], "Consumed")
        self.assertEqual(consumed["consumption_proof"]["payload_sha256"], expected_sha)

        # Acceptance rejects mismatched acceptance_proof sha256, succeeds with matching sha256
        with self.assertRaises(WorkshopCollaborationError):
            hub.mark_accepted(auth, did, acceptance_proof={"payload_sha256": "f" * 64})
        accepted = hub.mark_accepted(auth, did, acceptance_proof={"payload_sha256": expected_sha})
        self.assertEqual(accepted["stage"], "Accepted")
        self.assertEqual(accepted["acceptance_proof"]["payload_sha256"], expected_sha)


if __name__ == "__main__":
    unittest.main()
