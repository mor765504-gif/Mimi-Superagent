"""Tests for W10 hosted inference metering, invite gating, and BYOK non-deduction."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from assisthub_core.usage import query
from deploy.mimi_cli.chat_cli import StandaloneChatRuntime, UsageObservation
from deploy.mimi_cli.hosted_metering import (
    HostedMeteringService,
    HostedTariffConfig,
    InsufficientBalanceError,
    InvalidInviteError,
    InviteGate,
    InviteRequiredError,
    build_hosted_runtime_config,
    make_usage_callback,
)

SCHEMA_PATH = Path(__file__).resolve().parents[3] / "core" / "assisthub_core" / "schema_v1.sql"
FIXED_TIME = "2026-11-25T12:00:00+00:00"  # Wednesday 12:00 UTC (DeepSeek off-peak)
RANGE_START = "2026-11-25T00:00:00+00:00"
RANGE_END = "2026-11-26T00:00:00+00:00"


def _memory_core_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return conn


def _obs(
    *,
    attempt_id: str = "att-1",
    request_id: str = "req-1",
    idempotency_key: str = "idem-1",
    provider: str = "deepseek",
    requested_model: str = "deepseek-flash",
    observed_model: str | None = "deepseek-flash",
    billing_mode: str = "hosted",
    prompt_tokens: int | None = 1_000_000,
    completion_tokens: int | None = 500_000,
    raw_usage: dict | None = None,
    status: str = "ok",
) -> UsageObservation:
    total = (
        prompt_tokens + completion_tokens
        if prompt_tokens is not None and completion_tokens is not None
        else None
    )
    if raw_usage is None and (prompt_tokens is not None or completion_tokens is not None):
        raw_usage = {}
        if prompt_tokens is not None:
            raw_usage["prompt_tokens"] = prompt_tokens
        if completion_tokens is not None:
            raw_usage["completion_tokens"] = completion_tokens
    return UsageObservation(
        attempt_id=attempt_id,
        request_id=request_id,
        idempotency_key=idempotency_key,
        subsystem="chat_cli",
        provider=provider,
        requested_model=requested_model,
        observed_model=observed_model,
        billing_mode=billing_mode,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total,
        raw_usage=raw_usage,
        status=status,
    )


class InviteGateTest(unittest.TestCase):
    def test_create_validate_revoke_and_exhaust_invite(self):
        gate = InviteGate()
        inv = gate.create_invite("inv-alpha", balance_usd=5.0, max_uses=2, label="tester")
        self.assertEqual(inv.code, "inv-alpha")
        self.assertEqual(inv.balance_usd, 5.0)
        self.assertEqual(inv.used_count, 0)

        with self.assertRaises(InviteRequiredError):
            gate.validate_invite(None)
        with self.assertRaises(InviteRequiredError):
            gate.validate_invite("   ")
        with self.assertRaises(InvalidInviteError):
            gate.validate_invite("does-not-exist")

        self.assertIs(gate.validate_invite("inv-alpha"), inv)

        # Exhausted after max_uses reached
        inv.used_count = 2
        with self.assertRaises(InvalidInviteError):
            gate.validate_invite("inv-alpha")

        # Revoked invite fails closed even with remaining uses/balance
        inv2 = gate.create_invite("inv-beta", balance_usd=10.0, max_uses=5)
        gate.revoke_invite(inv2.code)
        with self.assertRaises(InvalidInviteError):
            gate.validate_invite("inv-beta")


class HostedMeteringServiceTest(unittest.TestCase):
    def test_hosted_turn_deduction_and_query_readback(self):
        db = _memory_core_db()
        gate = InviteGate()
        inv = gate.create_invite("inv-hosted-1", balance_usd=2.0, max_uses=5)
        # Controlled confirmed table so we can verify both "known" and default "estimated" paths.
        confirmed_table = {
            "deepseek": {
                "deepseek-flash": {"input": 0.15, "cached_input": 0.003, "output": 0.60}
            }
        }
        service = HostedMeteringService(
            db,
            invite_gate=gate,
            tariff_config=HostedTariffConfig(
                config_only=True,
                price_table=confirmed_table,
                unconfirmed_providers=frozenset(),
            ),
            clock=lambda: FIXED_TIME,
        )

        # 1M input ($0.15) + 0.5M output ($0.30) = $0.45
        res = service.record_observation(_obs(), invite_code="inv-hosted-1")
        self.assertFalse(res.idempotent_replay)
        self.assertTrue(res.ledger_written)
        self.assertEqual(res.cost_status, "known")
        self.assertAlmostEqual(res.cost_usd, 0.45, places=8)
        self.assertAlmostEqual(res.deducted_usd, 0.45, places=8)
        self.assertAlmostEqual(res.balance_after_usd, 1.55, places=8)
        self.assertEqual(inv.used_count, 1)

        summary = service.get_cost_summary(RANGE_START, RANGE_END, group_by="subsystem")
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["data"]["call_count"], 1)
        self.assertAlmostEqual(summary["data"]["known_cost_usd"], 0.45, places=8)
        self.assertEqual(summary["data"]["unknown_cost_calls"], 0)

    def test_idempotent_retry_charges_once(self):
        db = _memory_core_db()
        gate = InviteGate()
        inv = gate.create_invite("inv-idem", balance_usd=2.0)
        service = HostedMeteringService(db, invite_gate=gate, clock=lambda: FIXED_TIME)

        first = service.record_observation(
            _obs(attempt_id="att-a", idempotency_key="idem-same"),
            invite_code="inv-idem",
        )
        # Retry with same idempotency_key (even if attempt_id differs)
        retry_key = service.record_observation(
            _obs(attempt_id="att-b", idempotency_key="idem-same"),
            invite_code="inv-idem",
        )
        # Retry with same attempt_id on a fresh service instance sharing the same Core sqlite3 connection
        service2 = HostedMeteringService(db, invite_gate=gate, clock=lambda: FIXED_TIME)
        retry_attempt = service2.record_observation(
            _obs(attempt_id="att-a", idempotency_key="idem-other"),
            invite_code="inv-idem",
        )

        self.assertTrue(first.ledger_written)
        self.assertFalse(retry_key.ledger_written)
        self.assertTrue(retry_key.idempotent_replay)
        self.assertEqual(retry_key.deducted_usd, 0.0)
        self.assertFalse(retry_attempt.ledger_written)
        self.assertTrue(retry_attempt.idempotent_replay)
        self.assertEqual(retry_attempt.deducted_usd, 0.0)

        # Balance and used_count deducted only once
        self.assertAlmostEqual(inv.balance_usd, first.balance_after_usd, places=8)
        self.assertEqual(inv.used_count, 1)
        row_count = db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0]
        self.assertEqual(row_count, 1)

    def test_insufficient_balance_refusal(self):
        db = _memory_core_db()
        gate = InviteGate()
        gate.create_invite("inv-zero", balance_usd=0.0)
        gate.create_invite("inv-tiny", balance_usd=0.10)
        service = HostedMeteringService(
            db,
            invite_gate=gate,
            tariff_config=HostedTariffConfig(config_only=True, reserve_usd=0.20),
            clock=lambda: FIXED_TIME,
        )

        with self.assertRaises(InsufficientBalanceError):
            service.preflight("hosted", "inv-zero")
        with self.assertRaises(InsufficientBalanceError):
            service.preflight("hosted", "inv-tiny")

        # Even with reserve_usd=0, a turn costing $0.45 is refused when balance is $0.10
        service_no_reserve = HostedMeteringService(db, invite_gate=gate, clock=lambda: FIXED_TIME)
        with self.assertRaises(InsufficientBalanceError):
            service_no_reserve.record_observation(_obs(), invite_code="inv-tiny")
        self.assertAlmostEqual(gate.get_invite("inv-tiny").balance_usd, 0.10, places=8)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0], 0)

    def test_byok_turn_never_deducts_hosted_invite_balance(self):
        db = _memory_core_db()
        gate = InviteGate()
        inv = gate.create_invite("inv-keep", balance_usd=3.0)
        service = HostedMeteringService(db, invite_gate=gate, clock=lambda: FIXED_TIME)

        res = service.record_observation(
            _obs(attempt_id="att-byok", idempotency_key="idem-byok", billing_mode="byok"),
            invite_code="inv-keep",
        )
        self.assertEqual(res.deducted_usd, 0.0)
        self.assertIsNone(res.balance_after_usd)
        self.assertTrue(res.ledger_written)
        self.assertAlmostEqual(inv.balance_usd, 3.0, places=8)
        self.assertEqual(inv.used_count, 0)

    def test_missing_tokens_and_unpriced_models_remain_none_unknown_never_zero(self):
        db = _memory_core_db()
        gate = InviteGate()
        inv = gate.create_invite("inv-unk", balance_usd=5.0)
        service = HostedMeteringService(db, invite_gate=gate, clock=lambda: FIXED_TIME)

        # Case 1: missing/None token counts
        res_missing = service.record_observation(
            _obs(
                attempt_id="att-none-tokens",
                idempotency_key="idem-none-tokens",
                prompt_tokens=None,
                completion_tokens=None,
                raw_usage=None,
            ),
            invite_code="inv-unk",
        )
        self.assertIsNone(res_missing.cost_usd)
        self.assertEqual(res_missing.cost_status, "unknown")
        self.assertIsNone(res_missing.deducted_usd)
        self.assertAlmostEqual(inv.balance_usd, 5.0, places=8)

        # Case 2: unpriced provider/model
        res_unpriced = service.record_observation(
            _obs(
                attempt_id="att-unpriced",
                idempotency_key="idem-unpriced",
                provider="azure",
                requested_model="unlisted-deployment",
                observed_model="unlisted-deployment",
                prompt_tokens=1000,
                completion_tokens=500,
            ),
            invite_code="inv-unk",
        )
        self.assertIsNone(res_unpriced.cost_usd)
        self.assertEqual(res_unpriced.cost_status, "unknown")
        self.assertIsNone(res_unpriced.deducted_usd)

        rows = db.execute(
            "SELECT cost_usd, cost_status FROM usage_ledger ORDER BY attempt_id"
        ).fetchall()
        self.assertEqual(rows, [(None, "unknown"), (None, "unknown")])

        summary = query.get_ai_cost(db, RANGE_START, RANGE_END)
        self.assertEqual(summary["data"]["unknown_cost_calls"], 2)
        self.assertEqual(summary["data"]["known_cost_usd"], 0.0)
        self.assertEqual(summary["data"]["estimated_cost_usd"], 0.0)

    def test_pairs_with_standalone_chat_runtime_usage_callback(self):
        db = _memory_core_db()
        gate = InviteGate()
        inv = gate.create_invite("inv-rt", balance_usd=1.0, max_uses=3)
        service = HostedMeteringService(db, invite_gate=gate, clock=lambda: FIXED_TIME)

        cfg = build_hosted_runtime_config(invite_code="inv-rt", invite_gate=gate)
        self.assertEqual(cfg["provider_route"], {"kind": "hosted"})
        self.assertTrue(cfg["hosted_metering"]["config_only"])

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg_path = tmp / "mimi-config.json"
            key_path = tmp / "hosted-proxy-token.txt"
            key_path.write_text("proxy-session-token-placeholder\n", encoding="utf-8")
            os.chmod(key_path, 0o600)
            cfg["provider_key_file"] = str(key_path)
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            os.chmod(cfg_path, 0o600)

            def fake_caller(payload, provider_cfg):
                return {
                    "id": "resp-hosted-1",
                    "model": "deepseek-flash",
                    "choices": [{"message": {"role": "assistant", "content": "Hello hosted!"}}],
                    "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
                }

            runtime = StandaloneChatRuntime(
                state_root=tmp / "state",
                config_path=cfg_path,
                usage_callback=make_usage_callback(service, invite_code="inv-rt"),
                model_caller=fake_caller,
                env={},
            )
            reply = runtime.run_turn("hi")
            self.assertEqual(reply["status"], "ok")
            self.assertEqual(reply["text"], "Hello hosted!")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM usage_ledger").fetchone()[0], 1)
            # 1000 input * 0.15/1M + 500 output * 0.60/1M = 0.00045
            self.assertAlmostEqual(inv.balance_usd, 0.99955, places=8)
            self.assertEqual(inv.used_count, 1)


if __name__ == "__main__":
    unittest.main()
