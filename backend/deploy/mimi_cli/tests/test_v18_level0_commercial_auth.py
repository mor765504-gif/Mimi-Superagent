"""Tests for BZ12: Level0 Commercial Token Auth, Reserve/Settle, Cancellation Propagation & SSE Resume."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from deploy.mimi_cli.hosted_metering import (
    AccountBillingLedger,
    InsufficientBalanceError,
    PendingSettlementBlockedError,
)
from deploy.mimi_cli.level0_api import (
    AccountTokenVerifier,
    AuthenticationError,
    ClientAssertionRejectedError,
    Level0APIService,
    SessionAccessDeniedError,
)
from deploy.mimi_cli.native_service_registry import NativeServiceRegistry


class _Clock:
    def __init__(self, start: datetime | None = None):
        self.now = start or datetime(2026, 11, 30, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class Level0CommercialAuthTests(unittest.TestCase):
    def test_account_token_verification_and_client_assertion_rejection(self):
        clock = _Clock()
        with sqlite3.connect(":memory:", check_same_thread=False) as conn:
            ledger = AccountBillingLedger(conn, clock=lambda: clock())
            ledger.credit_paid("acct-1", Decimal("10.00"), idempotency_key="top-1")
            verifier = AccountTokenVerifier("server-signing-secret-v18", clock=clock)
            registry = NativeServiceRegistry(clock=clock)
            api = Level0APIService(
                registry,
                billing_ledger=ledger,
                token_verifier=verifier,
                require_verified_token=True,
                clock=clock,
            )

            tok = verifier.issue_token(
                account_id="acct-1",
                principal="user-1",
                billing_mode="hosted",
                route="official_t0",
                ttl_seconds=300,
            )

            # Missing / malformed / tampered / expired token fails closed
            with self.assertRaises(AuthenticationError):
                api.create_session()
            with self.assertRaises(AuthenticationError):
                api.create_session(account_token=tok[:-4] + "0000")

            # Client-asserted principal or billing_mode override rejected
            with self.assertRaises(ClientAssertionRejectedError):
                api.create_session(principal="spoofed-user", account_token=tok)
            with self.assertRaises(ClientAssertionRejectedError):
                api.create_session(client_mode="byok", account_token=tok)

            sess = api.create_session(account_token=tok, allowed_services=["github"])
            self.assertEqual(sess["principal"], "user-1")
            self.assertEqual(sess["account_id"], "acct-1")
            self.assertEqual(sess["client_mode"], "hosted")
            self.assertEqual(sess["route"], "official_t0")
            self.assertTrue(sess["token_verified"])

            sid = sess["session_id"]
            grant = registry.create_grant("user-1", "github", ["search_repos"])
            registry.set_credential("user-1", "github", "pat-ref-1")

            # Client-asserted price or usage rejected
            with self.assertRaises(ClientAssertionRejectedError):
                api.create_task(
                    sid, account_token=tok, service_id="github", action="search_repos",
                    params={"query": "mimi"}, grant_id=grant.grant_id, price=0.0,
                )
            with self.assertRaises(ClientAssertionRejectedError):
                api.create_task(
                    sid, account_token=tok, service_id="github", action="search_repos",
                    params={"query": "mimi"}, grant_id=grant.grant_id,
                    usage={"prompt_tokens": 1, "completion_tokens": 1},
                )

            # Cross-account access with another verified user's token denied (403)
            tok_other = verifier.issue_token(account_id="acct-2", principal="user-2", billing_mode="hosted")
            with self.assertRaises(SessionAccessDeniedError):
                api.resume_session(sid, account_token=tok_other)
            with self.assertRaises(SessionAccessDeniedError):
                list(api.stream_events(sid, account_token=tok_other))

            # Expired token fails closed
            clock.advance(301)
            with self.assertRaises(AuthenticationError):
                api.resume_session(sid, account_token=tok)

    def test_preflight_reserve_settle_release_and_pending_settlement(self):
        clock = _Clock()
        with sqlite3.connect(":memory:", check_same_thread=False) as conn:
            ledger = AccountBillingLedger(conn, clock=lambda: clock())
            ledger.credit_paid("acct-t0", Decimal("1.00"), idempotency_key="top-t0")
            verifier = AccountTokenVerifier("server-signing-secret-v18", clock=clock)
            registry = NativeServiceRegistry(clock=clock)
            api = Level0APIService(
                registry,
                billing_ledger=ledger,
                token_verifier=verifier,
                require_verified_token=True,
                clock=clock,
            )

            tok = verifier.issue_token(account_id="acct-t0", principal="u-t0", billing_mode="official_t0", route="official_t0")
            sess = api.create_session(account_token=tok, allowed_services=["github", "zhihu"])
            sid = sess["session_id"]

            g_gh = registry.create_grant("u-t0", "github", ["search_repos"])
            registry.set_credential("u-t0", "github", "pat-ref")
            calls = []

            def adapter_with_usage(**kw):
                calls.append(kw)
                return {
                    "repos": ["mimi/v18"],
                    "source": "GitHub",
                    "usage": {
                        "prompt_tokens": 200_000,
                        "prompt_cache_hit_tokens": 100_000,
                        "completion_tokens": 50_000,
                    },
                    "provider_request_id": "prov-req-1",
                }

            # Insufficient balance refuses BEFORE adapter runs
            with self.assertRaises(InsufficientBalanceError):
                api.create_task(
                    sid, account_token=tok, service_id="github", action="search_repos",
                    params={"query": "x"}, grant_id=g_gh.grant_id,
                    reserve_cny=Decimal("5.00"), adapter=adapter_with_usage,
                )
            self.assertEqual(len(calls), 0)

            # Successful execution reserves, settles exact usage (100k*0.05/1M + 100k*2.50/1M + 50k*10.00/1M = 0.005 + 0.25 + 0.50 = 0.755 CNY), releases unused
            t1 = api.create_task(
                sid, account_token=tok, service_id="github", action="search_repos",
                params={"query": "mimi"}, grant_id=g_gh.grant_id,
                reserve_cny=Decimal("0.90"), adapter=adapter_with_usage, idempotency_key="t-ok-1",
            )
            self.assertEqual(t1["status"], "completed")
            self.assertEqual(t1["receipt"]["billing"]["settled_micro"], 755_000)
            self.assertEqual(ledger.get_balance_summary("acct-t0")["paid_balance_micro"], 245_000)
            self.assertEqual(ledger.get_balance_summary("acct-t0")["reserved_micro"], 0)

            # WAIT_AUTH releases reservation cleanly
            g_zh = registry.create_grant("u-t0", "zhihu", ["search_site"])
            t_wait = api.create_task(
                sid, account_token=tok, service_id="zhihu", action="search_site",
                params={"query": "test"}, grant_id=g_zh.grant_id,
                reserve_cny=Decimal("0.20"), idempotency_key="t-wait-1",
            )
            self.assertEqual(t_wait["status"], "wait_auth")
            self.assertEqual(ledger.get_balance_summary("acct-t0")["reserved_micro"], 0)
            self.assertEqual(ledger.get_balance_summary("acct-t0")["paid_balance_micro"], 245_000)

            # Missing upstream usage -> stays pending_settlement and blocks follow-up spend
            t_missing = api.create_task(
                sid, account_token=tok, service_id="github", action="search_repos",
                params={"query": "no-usage"}, grant_id=g_gh.grant_id,
                reserve_cny=Decimal("0.20"),
                adapter=lambda **kw: {"repos": ["mimi/v18"], "source": "GitHub"},
                idempotency_key="t-unk-usage",
            )
            self.assertEqual(t_missing["receipt"]["billing"]["status"], "pending_settlement")
            with self.assertRaises(PendingSettlementBlockedError):
                api.create_task(
                    sid, account_token=tok, service_id="github", action="search_repos",
                    params={"query": "blocked"}, grant_id=g_gh.grant_id,
                    reserve_cny=Decimal("0.01"), adapter=adapter_with_usage,
                )

    def test_executor_cancel_propagation_partial_effects_and_late_receipt_protection(self):
        clock = _Clock()
        with sqlite3.connect(":memory:", check_same_thread=False) as conn:
            ledger = AccountBillingLedger(conn, clock=lambda: clock())
            ledger.credit_paid("acct-c", Decimal("5.00"), idempotency_key="top-c")
            verifier = AccountTokenVerifier("server-signing-secret-v18", clock=clock)
            registry = NativeServiceRegistry(clock=clock)
            api = Level0APIService(
                registry,
                billing_ledger=ledger,
                token_verifier=verifier,
                require_verified_token=True,
                clock=clock,
            )

            tok = verifier.issue_token(account_id="acct-c", principal="u-c", billing_mode="hosted")
            sess = api.create_session(account_token=tok, allowed_services=["github"])
            sid = sess["session_id"]

            cancel_ev = threading.Event()
            callback_calls = []
            task = api.begin_task(
                sid,
                account_token=tok,
                service_id="github",
                action="search_repos",
                reserve_cny=Decimal("1.00"),
                cancel_event=cancel_ev,
                cancel_callback=lambda tid: callback_calls.append(tid),
            )
            tid = task["task_id"]
            self.assertEqual(task["status"], "running")

            # cancel_task signals executor handle and transitions to 'cancelling' (not terminal 'cancelled' yet)
            cancelling = api.cancel_task(tid, account_token=tok)
            self.assertTrue(cancel_ev.is_set())
            self.assertEqual(callback_calls, [tid])
            self.assertEqual(cancelling["status"], "cancelling")

            # Executor acknowledges stop with partial already-executed effects & real usage -> settles partial & transitions to 'cancelled'
            finalized = api.complete_task_execution(
                tid,
                account_token=tok,
                executed_effects=[{"step": 1, "action": "partial_fetch"}],
                upstream_usage={"prompt_tokens": 100_000, "completion_tokens": 10_000},
            )
            self.assertEqual(finalized["status"], "cancelled")
            self.assertEqual(finalized["receipt"]["effect_status"], "partial_executed_before_cancel")
            # 100k*2.50/1M + 10k*10.00/1M = 0.25 + 0.10 = 0.35 CNY
            self.assertEqual(finalized["receipt"]["billing"]["settled_micro"], 350_000)
            self.assertEqual(ledger.get_balance_summary("acct-c")["paid_balance_micro"], 4_650_000)

            # Late receipt arriving after terminal 'cancelled' MUST NOT overwrite status or receipt!
            late = api.complete_task_execution(
                tid,
                account_token=tok,
                status="completed",
                result={"late": True},
            )
            self.assertTrue(late["late_receipt_ignored"])
            self.assertEqual(late["status"], "cancelled")
            self.assertEqual(api.get_task(tid, account_token=tok)["status"], "cancelled")

    def test_sse_last_event_id_resume_backpressure_and_disconnect_recovery(self):
        clock = _Clock()
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "l0_sse.sqlite3"
            verifier = AccountTokenVerifier("server-signing-secret-v18", clock=clock)
            reg1 = NativeServiceRegistry(clock=clock)
            api1 = Level0APIService(reg1, token_verifier=verifier, require_verified_token=True, clock=clock, state_db_path=db_path)

            tok = verifier.issue_token(account_id="acct-sse", principal="u-sse", billing_mode="byok")
            sess = api1.create_session(account_token=tok, allowed_services=["zhihu"])
            sid = sess["session_id"]

            for i in range(4):
                api1.create_task(sid, account_token=tok, service_id="zhihu", discover_only=True, idempotency_key=f"d-{i}")

            # Bounded backpressure page 1 (max_events=3)
            page1 = list(api1.stream_events(sid, account_token=tok, max_events=3, max_buffer=3))
            self.assertEqual(len(page1), 3)
            last_id = page1[-1].splitlines()[0].split(": ", 1)[1]
            api1.close()

            # Simulate disconnect + cold restart recovery using Last-Event-ID
            reg2 = NativeServiceRegistry(clock=clock)
            api2 = Level0APIService(reg2, token_verifier=verifier, require_verified_token=True, clock=clock, state_db_path=db_path)
            try:
                page2 = list(api2.stream_events(sid, account_token=tok, last_event_id=last_id))
                self.assertTrue(len(page2) >= 6)
                seqs1 = [json.loads(f.splitlines()[2][6:])["seq"] for f in page1]
                seqs2 = [json.loads(f.splitlines()[2][6:])["seq"] for f in page2]
                self.assertEqual(seqs1, [1, 2, 3])
                self.assertEqual(seqs2[0], 4)

                # Cursor belonging to a different session is rejected (403)
                with self.assertRaises(SessionAccessDeniedError):
                    list(api2.stream_events(sid, account_token=tok, last_event_id="l0s-other:2"))

                paged = api2.read_events_page(sid, account_token=tok, after_seq=0, limit=4)
                self.assertTrue(paged["has_more"])
                self.assertEqual(len(paged["events"]), 4)
            finally:
                api2.close()


if __name__ == "__main__":
    unittest.main()
