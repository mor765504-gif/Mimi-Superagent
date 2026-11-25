"""Hosted inference metering, invite-code gating, and BYOK non-deduction (W10 / A10).

Reuses ``assisthub_core.usage.{normalize, pricing, ledger, query}`` over an
injected ``sqlite3.Connection`` (the canonical ``usage_ledger`` table, never a
second standalone billing database) and consumes ``SEAM-01`` ``UsageObservation``
records emitted by ``chat_cli.StandaloneChatRuntime(usage_callback=...)``.

Constraints enforced here:
- No real payment / Stripe / Alipay integration.
- No invented credentials or upstream API keys.
- Tariff rates remain explicitly configurable (``config_only=True``).
- Missing or unpriced token/cost values stay ``None`` / ``"unknown"`` (never ``0``).
- BYOK turns never deduct hosted invite balances.
- Retries with the same ``idempotency_key`` or ``attempt_id`` never double-charge.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import sqlite3
from typing import Callable
import uuid

from assisthub_core.usage import ledger, normalize, pricing, query

from .chat_cli import UsageObservation

__all__ = [
    "HostedMeteringError",
    "InviteRequiredError",
    "InvalidInviteError",
    "InsufficientBalanceError",
    "InviteRecord",
    "HostedTariffConfig",
    "MeteringResult",
    "InviteGate",
    "HostedMeteringService",
    "make_usage_callback",
    "build_hosted_runtime_config",
]


class HostedMeteringError(RuntimeError):
    """Base error for hosted inference invite gating and balance settlement."""


class InviteRequiredError(HostedMeteringError):
    """Raised when hosted inference is requested without an invite code."""


class InvalidInviteError(HostedMeteringError):
    """Raised when an invite code is unknown, revoked, or exhausted."""


class InsufficientBalanceError(HostedMeteringError):
    """Raised when a hosted invite balance is <= 0 or below reserve/charge."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _map_billing_mode(obs_billing_mode: str) -> str:
    """Map SEAM-01 billing_mode ('byok'|'hosted'|'unknown') to Core BILLING_MODES."""
    if obs_billing_mode in ("byok", "hosted"):
        return "api"
    return "unknown"


@dataclass
class InviteRecord:
    """In-memory invite code state for gated hosted inference."""
    code: str
    balance_usd: float
    max_uses: int | None = None
    used_count: int = 0
    revoked: bool = False
    label: str = ""
    created_at: str = field(default_factory=_utc_now_iso)
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class HostedTariffConfig:
    """Explicitly configurable hosted tariff settings (config_only=True)."""
    config_only: bool = True
    price_table: dict | None = None
    unconfirmed_providers: frozenset[str] | None = None
    reserve_usd: float = 0.0
    log_byok_usage: bool = True
    billing_note: str = "config_only_no_live_payment"


@dataclass(frozen=True)
class MeteringResult:
    """Outcome of recording a UsageObservation."""
    attempt_id: str
    idempotency_key: str
    billing_mode: str
    cost_usd: float | None
    cost_status: str
    deducted_usd: float | None
    balance_after_usd: float | None
    ledger_written: bool
    idempotent_replay: bool
    usage_record: dict


class InviteGate:
    """Fail-closed invite-code gate for hosted inference."""

    def __init__(self, invites: dict[str, InviteRecord] | None = None):
        self._invites: dict[str, InviteRecord] = dict(invites or {})

    def create_invite(
        self,
        code: str | None = None,
        *,
        balance_usd: float,
        max_uses: int | None = None,
        label: str = "",
        metadata: dict | None = None,
    ) -> InviteRecord:
        if isinstance(balance_usd, bool) or not isinstance(balance_usd, (int, float)) or balance_usd < 0:
            raise ValueError("balance_usd_must_be_nonnegative_number")
        if max_uses is not None and (isinstance(max_uses, bool) or not isinstance(max_uses, int) or max_uses <= 0):
            raise ValueError("max_uses_must_be_positive_int")
        resolved_code = (code if code is not None else f"mimi-inv-{uuid.uuid4().hex[:10]}").strip()
        if not resolved_code:
            raise ValueError("invite_code_must_be_nonempty")
        if resolved_code in self._invites:
            raise ValueError(f"invite_code_already_exists:{resolved_code}")
        record = InviteRecord(
            code=resolved_code,
            balance_usd=round(float(balance_usd), 8),
            max_uses=max_uses,
            label=label,
            metadata=dict(metadata or {}),
        )
        self._invites[resolved_code] = record
        return record

    def get_invite(self, code: str) -> InviteRecord | None:
        return self._invites.get(code)

    def revoke_invite(self, code: str) -> InviteRecord:
        record = self._invites.get(code)
        if record is None:
            raise InvalidInviteError(f"invite_code_not_found:{code}")
        record.revoked = True
        return record

    def validate_invite(
        self,
        code: str | None,
        *,
        min_balance_usd: float = 0.0,
        require_positive_balance: bool = True,
    ) -> InviteRecord:
        if not isinstance(code, str) or not code.strip():
            raise InviteRequiredError("invite_code_required_for_hosted_mode")
        normalized = code.strip()
        record = self._invites.get(normalized)
        if record is None:
            raise InvalidInviteError(f"invite_code_not_found:{normalized}")
        if record.revoked:
            raise InvalidInviteError(f"invite_code_revoked:{normalized}")
        if record.max_uses is not None and record.used_count >= record.max_uses:
            raise InvalidInviteError(f"invite_code_exhausted:{normalized}")
        if require_positive_balance and record.balance_usd <= 0.0:
            raise InsufficientBalanceError(f"insufficient_hosted_balance:{record.balance_usd}")
        if record.balance_usd < min_balance_usd:
            raise InsufficientBalanceError(
                f"hosted_balance_below_reserve:{record.balance_usd}<{min_balance_usd}"
            )
        return record

    def check_preflight(
        self,
        billing_mode: str,
        invite_code: str | None = None,
        *,
        min_balance_usd: float = 0.0,
    ) -> InviteRecord | None:
        if billing_mode == "byok":
            return None
        if billing_mode == "hosted":
            return self.validate_invite(
                invite_code,
                min_balance_usd=min_balance_usd,
                require_positive_balance=True,
            )
        raise HostedMeteringError(f"unsupported_hosted_billing_mode:{billing_mode}")


class HostedMeteringService:
    """Meters UsageObservation events into Core usage_ledger with invite-code billing."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        invite_gate: InviteGate | None = None,
        tariff_config: HostedTariffConfig | None = None,
        clock: Callable[[], str] | None = None,
    ):
        if not isinstance(conn, sqlite3.Connection):
            raise TypeError("conn must be an injected sqlite3.Connection using usage_ledger schema")
        self.conn = conn
        self.invite_gate = invite_gate if invite_gate is not None else InviteGate()
        self.tariff_config = tariff_config if tariff_config is not None else HostedTariffConfig()
        self._clock = clock or _utc_now_iso
        self._settled_by_key: dict[str, MeteringResult] = {}
        self._settled_by_attempt: dict[str, MeteringResult] = {}

    def preflight(self, billing_mode: str, invite_code: str | None = None) -> InviteRecord | None:
        return self.invite_gate.check_preflight(
            billing_mode,
            invite_code,
            min_balance_usd=self.tariff_config.reserve_usd,
        )

    def _replay_result(self, prior: MeteringResult, obs: UsageObservation) -> MeteringResult:
        # On idempotent replay, never deduct again; preserve original cost/status.
        deducted = 0.0 if prior.billing_mode == "byok" else (0.0 if prior.cost_usd is not None else None)
        return MeteringResult(
            attempt_id=obs.attempt_id,
            idempotency_key=obs.idempotency_key,
            billing_mode=prior.billing_mode,
            cost_usd=prior.cost_usd,
            cost_status=prior.cost_status,
            deducted_usd=deducted,
            balance_after_usd=prior.balance_after_usd,
            ledger_written=False,
            idempotent_replay=True,
            usage_record=dict(prior.usage_record),
        )

    def _normalize_and_price(self, obs: UsageObservation, *, started_at: str) -> dict:
        raw_usage = dict(obs.raw_usage) if isinstance(obs.raw_usage, dict) else {}
        if obs.prompt_tokens is not None and "prompt_tokens" not in raw_usage and "input_tokens" not in raw_usage:
            raw_usage["prompt_tokens"] = obs.prompt_tokens
        if (
            obs.completion_tokens is not None
            and "completion_tokens" not in raw_usage
            and "output_tokens" not in raw_usage
        ):
            raw_usage["completion_tokens"] = obs.completion_tokens

        rec = normalize.from_generic_usage(
            raw_usage if raw_usage else None,
            attempt_id=obs.attempt_id,
            subsystem=obs.subsystem,
            provider=obs.provider,
            requested_model=obs.requested_model,
            response_model=obs.observed_model,
            billing_mode=_map_billing_mode(obs.billing_mode),
            request_id=obs.request_id,
            started_at=started_at,
        )
        return pricing.price(
            rec,
            table=self.tariff_config.price_table,
            unconfirmed=self.tariff_config.unconfirmed_providers,
        )

    def record_observation(
        self,
        obs: UsageObservation,
        *,
        invite_code: str | None = None,
        started_at: str | None = None,
    ) -> MeteringResult:
        if obs.idempotency_key and obs.idempotency_key in self._settled_by_key:
            return self._replay_result(self._settled_by_key[obs.idempotency_key], obs)
        if obs.attempt_id in self._settled_by_attempt:
            return self._replay_result(self._settled_by_attempt[obs.attempt_id], obs)

        invite: InviteRecord | None = None
        if obs.billing_mode == "hosted":
            invite = self.invite_gate.validate_invite(
                invite_code,
                min_balance_usd=self.tariff_config.reserve_usd,
                require_positive_balance=True,
            )

        priced = self._normalize_and_price(obs, started_at=started_at or self._clock())
        cost_usd = priced["cost_usd"]
        cost_status = priced["cost_status"]

        if obs.billing_mode == "hosted":
            assert invite is not None
            if cost_usd is not None and invite.balance_usd < cost_usd:
                raise InsufficientBalanceError(
                    f"hosted_balance_below_charge:{invite.balance_usd}<{cost_usd}"
                )
            wrote = ledger.record(self.conn, priced)
            if not wrote:
                # Row already existed in usage_ledger (e.g., across service restart): never double-charge.
                result = MeteringResult(
                    attempt_id=obs.attempt_id,
                    idempotency_key=obs.idempotency_key,
                    billing_mode=obs.billing_mode,
                    cost_usd=cost_usd,
                    cost_status=cost_status,
                    deducted_usd=0.0 if cost_usd is not None else None,
                    balance_after_usd=invite.balance_usd,
                    ledger_written=False,
                    idempotent_replay=True,
                    usage_record=priced,
                )
            else:
                if cost_usd is not None:
                    invite.balance_usd = round(invite.balance_usd - cost_usd, 8)
                    deducted_usd: float | None = cost_usd
                else:
                    # Unknown cost stays None; never coerce to 0 or charge a fabricated amount.
                    deducted_usd = None
                invite.used_count += 1
                result = MeteringResult(
                    attempt_id=obs.attempt_id,
                    idempotency_key=obs.idempotency_key,
                    billing_mode=obs.billing_mode,
                    cost_usd=cost_usd,
                    cost_status=cost_status,
                    deducted_usd=deducted_usd,
                    balance_after_usd=invite.balance_usd,
                    ledger_written=True,
                    idempotent_replay=False,
                    usage_record=priced,
                )
        elif obs.billing_mode == "byok":
            wrote = ledger.record(self.conn, priced) if self.tariff_config.log_byok_usage else False
            result = MeteringResult(
                attempt_id=obs.attempt_id,
                idempotency_key=obs.idempotency_key,
                billing_mode=obs.billing_mode,
                cost_usd=cost_usd,
                cost_status=cost_status,
                deducted_usd=0.0,
                balance_after_usd=None,
                ledger_written=wrote,
                idempotent_replay=False,
                usage_record=priced,
            )
        else:
            wrote = ledger.record(self.conn, priced)
            result = MeteringResult(
                attempt_id=obs.attempt_id,
                idempotency_key=obs.idempotency_key,
                billing_mode=obs.billing_mode,
                cost_usd=cost_usd,
                cost_status=cost_status,
                deducted_usd=None,
                balance_after_usd=None,
                ledger_written=wrote,
                idempotent_replay=False,
                usage_record=priced,
            )

        if obs.idempotency_key:
            self._settled_by_key[obs.idempotency_key] = result
        self._settled_by_attempt[obs.attempt_id] = result
        return result

    def get_cost_summary(self, since: str, until: str, *, group_by: str | None = None) -> dict:
        return query.get_ai_cost(self.conn, since, until, group_by=group_by)


def make_usage_callback(
    service: HostedMeteringService,
    *,
    invite_code: str | None = None,
) -> Callable[[UsageObservation], MeteringResult]:
    """Build a SEAM-01 ``usage_callback`` for ``chat_cli.StandaloneChatRuntime``."""

    def _callback(obs: UsageObservation) -> MeteringResult:
        return service.record_observation(obs, invite_code=invite_code)

    return _callback


def build_hosted_runtime_config(
    *,
    invite_code: str | None = None,
    invite_gate: InviteGate | None = None,
    provider: str = "deepseek",
    model: str = "deepseek-flash",
    tariff_config: HostedTariffConfig | None = None,
) -> dict:
    """Build a config-only hosted-mode config projection without inventing credentials."""
    cfg_tariff = tariff_config or HostedTariffConfig(config_only=True)
    if invite_gate is not None:
        invite_gate.validate_invite(
            invite_code,
            min_balance_usd=cfg_tariff.reserve_usd,
            require_positive_balance=True,
        )
    elif not isinstance(invite_code, str) or not invite_code.strip():
        raise InviteRequiredError("invite_code_required_for_hosted_mode")

    return {
        "provider": provider,
        "model": model,
        "provider_route": {"kind": "hosted"},
        "hosted_metering": {
            "config_only": cfg_tariff.config_only,
            "pricing_version": pricing.PRICING_VERSION,
            "reserve_usd": cfg_tariff.reserve_usd,
            "invite_code_present": True,
        },
    }
