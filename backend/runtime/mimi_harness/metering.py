"""Universal Cross-Provider Token Metering for Mimi Harness.

Covers every inference path inside Mimi (main agent, subagents, background tasks,
search summarization, context compaction, local Ollama/MLX) plus optional external
CLI history imports (Codex, Claude Code, Gemini CLI) while keeping source origins
distinct to prevent double counting.

Normalizes provider usage shapes into both:
1. Upstream `@earendil-works/pi-ai` `Usage` shape:
   `{input, output, cacheRead, cacheWrite, totalTokens, cost}`
2. Core `usage_ledger` SQLite schema (`input_tokens` includes cache tokens so
   `cached_input_tokens <= input_tokens` always holds, `output_tokens` includes
   reasoning tokens, and `total_tokens == input_tokens + output_tokens`).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import threading
from typing import Any, Iterable, Mapping, Optional
from urllib.parse import urlparse


PROVIDER_FAMILY_LABELS: dict[str, tuple[str, str]] = {
    "openai": ("OpenAI / Codex", "OpenAI / Codex"),
    "anthropic": ("Anthropic / Claude", "Anthropic / Claude"),
    "google": ("Google / Gemini", "Google / Gemini"),
    "deepseek": ("DeepSeek", "DeepSeek"),
    "xai": ("xAI / Grok", "xAI / Grok"),
    "openrouter": ("OpenRouter", "OpenRouter"),
    "local": ("本地模型 (Ollama / MLX)", "Local Models (Ollama / MLX)"),
    "other": ("其他 OpenAI 兼容模型", "Other OpenAI-Compatible"),
}


def classify_provider_family(
    provider_id: str,
    *,
    base_url: str = "",
    model_id: str = "",
) -> str:
    """Map any provider / endpoint / model into canonical display family."""
    pid = (provider_id or "").strip().lower()
    url = (base_url or "").strip().lower()
    mid = (model_id or "").strip().lower()
    host = urlparse(url).hostname or "" if url else ""

    if pid in ("ollama", "mlx", "mlx-local", "mlx_local", "lmstudio", "vllm", "llamacpp", "llama.cpp") or pid.startswith("local"):
        return "local"
    if pid in ("openrouter",) or "openrouter.ai" in url:
        return "openrouter"
    if pid in ("openai", "openai-codex", "codex", "chatgpt", "azure-openai", "faux") or "api.openai.com" in url or "chatgpt.com" in url:
        return "openai"
    if pid in ("anthropic", "claude") or "api.anthropic.com" in url:
        return "anthropic"
    if pid in ("google", "google-ai-ultra", "gemini", "vertex", "google-vertex") or "generativelanguage.googleapis.com" in url:
        return "google"
    if pid in ("xai", "x-ai", "grok") or "api.x.ai" in url or mid.startswith("grok"):
        return "xai"
    if pid in ("deepseek",) or "api.deepseek.com" in url or mid.startswith("deepseek"):
        return "deepseek"
    if host in ("127.0.0.1", "localhost", "::1"):
        return "local"
    if mid.startswith(("gpt-", "o1", "o3", "o4", "codex")):
        return "openai"
    if mid.startswith("claude"):
        return "anthropic"
    if mid.startswith("gemini"):
        return "google"
    return "other"


def infer_billing_mode(
    provider_id: str,
    *,
    protocol: str = "",
    explicit: Optional[str] = None,
) -> str:
    """Infer Core-compatible billing_mode (`api` | `subscription` | `free` | `unknown`)."""
    if explicit in ("api", "subscription", "free", "unknown"):
        return explicit
    pid = (provider_id or "").strip().lower()
    proto = (protocol or "").strip().lower()
    if pid in ("openai-codex", "google-ai-ultra") or proto in ("codex_responses", "google_ai_ultra", "gemini_interactions"):
        return "subscription"
    if pid in ("ollama", "mlx", "mlx-local", "mlx_local", "lmstudio", "vllm", "llamacpp", "llama.cpp") or proto in ("mlx_local", "ollama_native"):
        return "free"
    if pid:
        return "api"
    return "unknown"


def _opt_nonneg_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, float):
        if not math.isfinite(val) or not val.is_integer():
            return None
        iv = int(val)
    elif isinstance(val, int):
        iv = val
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            iv = int(s)
        except ValueError:
            return None
    else:
        return None
    return iv if iv >= 0 else None


def _opt_nonneg_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        fv = float(val)
        return fv if math.isfinite(fv) and fv >= 0.0 else None
    return None


@dataclass(frozen=True)
class NormalizedUsage:
    input_non_cached: Optional[int]
    input_tokens: Optional[int]  # includes cache_read + cache_write (Core ledger invariant)
    cached_input_tokens: Optional[int]
    cache_write_tokens: Optional[int]
    output_tokens: Optional[int]  # includes reasoning_tokens
    reasoning_tokens: Optional[int]
    total_tokens: Optional[int]
    usage_status: str  # "known" | "estimated" | "unknown"
    provider_family: str
    billing_mode: str  # Core enum: "api" | "subscription" | "free" | "unknown"
    cost_usd: Optional[float]
    cost_status: str  # "known" | "estimated" | "unknown"
    pricing_version: Optional[str]
    raw_usage: dict[str, Any]

    def to_pi_usage_dict(self) -> dict[str, Any]:
        """Return upstream `@earendil-works/pi-ai` Usage shape."""
        cost_obj = {
            "input": 0.0,
            "output": 0.0,
            "cacheRead": 0.0,
            "cacheWrite": 0.0,
            "total": float(self.cost_usd) if self.cost_usd is not None else 0.0,
        }
        return {
            "input": self.input_non_cached or 0,
            "output": self.output_tokens or 0,
            "cacheRead": self.cached_input_tokens or 0,
            "cacheWrite": self.cache_write_tokens or 0,
            "totalTokens": self.total_tokens or 0,
            "cost": cost_obj,
        }

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
            "usage_status": self.usage_status,
            "provider_family": self.provider_family,
            "billing_mode": self.billing_mode,
            "cost_usd": self.cost_usd,
            "cost_status": self.cost_status,
            "pi_usage": self.to_pi_usage_dict(),
        }


def normalize_usage(
    raw_usage: Optional[Mapping[str, Any]],
    *,
    provider_id: str,
    protocol: str = "",
    model_id: str = "",
    base_url: str = "",
    billing_mode: Optional[str] = None,
    estimated_bytes: Optional[int] = None,
) -> NormalizedUsage:
    """Normalize any provider or Pi AI SDK usage object without double counting."""
    raw = dict(raw_usage) if isinstance(raw_usage, Mapping) else {}
    family = classify_provider_family(provider_id, base_url=base_url, model_id=model_id)
    b_mode = infer_billing_mode(provider_id, protocol=protocol, explicit=billing_mode)

    input_non_cached: Optional[int] = None
    input_total: Optional[int] = None
    cache_read: Optional[int] = None
    cache_write: Optional[int] = None
    output_total: Optional[int] = None
    reasoning: Optional[int] = None
    total_tokens: Optional[int] = None
    usage_status = "unknown"
    cost_usd: Optional[float] = None
    cost_status = "unknown"
    pricing_version: Optional[str] = None

    # 1. Upstream @earendil-works/pi-ai Usage shape:
    #    {input, output, cacheRead, cacheWrite, totalTokens, cost}
    if any(k in raw for k in ("cacheRead", "cacheWrite", "totalTokens")):
        pi_in = _opt_nonneg_int(raw.get("input")) or 0
        pi_out = _opt_nonneg_int(raw.get("output")) or 0
        pi_cr = _opt_nonneg_int(raw.get("cacheRead")) or 0
        pi_cw = _opt_nonneg_int(raw.get("cacheWrite")) or 0
        pi_tot = _opt_nonneg_int(raw.get("totalTokens"))
        input_non_cached = pi_in
        cache_read = pi_cr
        cache_write = pi_cw
        input_total = pi_in + pi_cr + pi_cw
        output_total = pi_out
        reasoning = _opt_nonneg_int(raw.get("reasoningTokens"))
        if pi_tot is not None and pi_tot >= (input_total + output_total):
            total_tokens = pi_tot
            # In rare upstream cases where totalTokens includes input+output and pi_in already included cacheRead:
        elif pi_tot is not None and pi_tot == (pi_in + pi_out) and (pi_cr > 0 or pi_cw > 0):
            # Upstream passed inclusive input alongside cacheRead: do NOT double count
            input_total = pi_in
            input_non_cached = max(0, pi_in - pi_cr - pi_cw)
            total_tokens = pi_tot
        else:
            total_tokens = input_total + output_total
        usage_status = "known"
        cost_map = raw.get("cost") if isinstance(raw.get("cost"), Mapping) else {}
        parsed_cost = _opt_nonneg_float(cost_map.get("total"))
        if parsed_cost is not None and parsed_cost > 0:
            cost_usd = round(parsed_cost, 8)
            cost_status = "known"
            pricing_version = "pi-ai-sdk-v1"

    # 2. Anthropic Messages API shape (input_tokens EXCLUDES cache_read & cache_creation):
    elif protocol == "anthropic_messages" or any(
        k in raw for k in ("cache_read_input_tokens", "cache_creation_input_tokens")
    ):
        a_in = _opt_nonneg_int(raw.get("input_tokens"))
        a_out = _opt_nonneg_int(raw.get("output_tokens"))
        if a_in is not None or a_out is not None:
            in_val = a_in or 0
            out_val = a_out or 0
            cr_val = _opt_nonneg_int(raw.get("cache_read_input_tokens")) or 0
            cw_val = _opt_nonneg_int(raw.get("cache_creation_input_tokens")) or 0
            input_non_cached = in_val
            cache_read = cr_val
            cache_write = cw_val
            input_total = in_val + cr_val + cw_val
            output_total = out_val
            reasoning = _opt_nonneg_int(raw.get("thinking_tokens"))
            total_tokens = input_total + output_total
            usage_status = "known"

    # 3. Google Gemini API shape ({promptTokenCount, candidatesTokenCount, thoughtsTokenCount, totalTokenCount}):
    elif any(k in raw for k in ("promptTokenCount", "candidatesTokenCount", "totalTokenCount")):
        p_tok = _opt_nonneg_int(raw.get("promptTokenCount")) or 0
        c_tok = _opt_nonneg_int(raw.get("candidatesTokenCount")) or 0
        t_tok = _opt_nonneg_int(raw.get("thoughtsTokenCount")) or 0
        cc_tok = _opt_nonneg_int(raw.get("cachedContentTokenCount")) or 0
        api_tot = _opt_nonneg_int(raw.get("totalTokenCount"))
        input_total = p_tok
        cache_read = min(cc_tok, p_tok)
        cache_write = 0
        input_non_cached = max(0, p_tok - cache_read)
        reasoning = t_tok
        if api_tot is not None and api_tot >= p_tok:
            # Prefer API totalTokenCount minus promptTokenCount so thoughtsTokenCount is neither dropped nor double-counted.
            output_total = max(c_tok, api_tot - p_tok)
        else:
            output_total = c_tok + t_tok
        total_tokens = input_total + output_total
        usage_status = "known"

    # 4. OpenAI Chat / DeepSeek / OpenRouter / xAI / Ollama / MLX ({prompt_tokens, completion_tokens}):
    #    prompt_tokens ALREADY includes cached tokens; completion_tokens ALREADY includes reasoning tokens.
    elif "prompt_tokens" in raw or "completion_tokens" in raw:
        p_tok = _opt_nonneg_int(raw.get("prompt_tokens"))
        c_tok = _opt_nonneg_int(raw.get("completion_tokens"))
        if p_tok is not None or c_tok is not None:
            in_val = p_tok or 0
            out_val = c_tok or 0
            cached_raw = _opt_nonneg_int(raw.get("prompt_cache_hit_tokens"))
            if cached_raw is None:
                cached_raw = _opt_nonneg_int((raw.get("prompt_tokens_details") or {}).get("cached_tokens"))
            cached_val = min(cached_raw or 0, in_val)
            reason_val = _opt_nonneg_int((raw.get("completion_tokens_details") or {}).get("reasoning_tokens"))
            input_total = in_val
            cache_read = cached_val
            cache_write = 0
            input_non_cached = max(0, in_val - cached_val)
            output_total = out_val
            reasoning = reason_val
            total_tokens = input_total + output_total
            usage_status = "known"
            explicit_cost = _opt_nonneg_float(raw.get("cost"))
            if explicit_cost is not None:
                cost_usd = round(explicit_cost, 8)
                cost_status = "known"
                pricing_version = "provider-reported-v1"

    # 5. OpenAI / Codex Responses shape ({input_tokens, output_tokens, input_tokens_details.cached_tokens}):
    #    input_tokens ALREADY includes cached_tokens; output_tokens ALREADY includes reasoning_tokens.
    elif "input_tokens" in raw or "output_tokens" in raw:
        i_tok = _opt_nonneg_int(raw.get("input_tokens"))
        o_tok = _opt_nonneg_int(raw.get("output_tokens"))
        if i_tok is not None or o_tok is not None:
            in_val = i_tok or 0
            out_val = o_tok or 0
            cached_raw = _opt_nonneg_int(raw.get("cached_input_tokens"))
            if cached_raw is None:
                cached_raw = _opt_nonneg_int((raw.get("input_tokens_details") or {}).get("cached_tokens"))
            cached_val = min(cached_raw or 0, in_val)
            reason_val = _opt_nonneg_int((raw.get("output_tokens_details") or {}).get("reasoning_tokens"))
            input_total = in_val
            cache_read = cached_val
            cache_write = 0
            input_non_cached = max(0, in_val - cached_val)
            output_total = out_val
            reasoning = reason_val
            total_tokens = input_total + output_total
            usage_status = "known"

    # 6. Fallback when provider omitted usage: honest estimation (only if bytes given) or unknown (never fabricate 0)
    if usage_status == "unknown":
        est = _opt_nonneg_int(estimated_bytes)
        if est is not None and est > 0:
            est_tokens = max(1, (est + 3) // 4)
            input_total = est_tokens
            input_non_cached = est_tokens
            cache_read = 0
            cache_write = 0
            output_total = 0
            total_tokens = est_tokens
            usage_status = "estimated"
            raw = {**raw, "estimated_from": "byte_count", "byte_count": est, "bytes_per_token": 4}

    # Cost accounting rule:
    # - Local / free providers cost $0.00 (tokens still recorded!)
    # - Subscription plans record tokens normally with unknown per-token cost unless reported
    if cost_status == "unknown" and b_mode == "free":
        cost_usd = 0.0
        cost_status = "known" if usage_status == "known" else "estimated"
        pricing_version = "local-free-v1"

    return NormalizedUsage(
        input_non_cached=input_non_cached,
        input_tokens=input_total,
        cached_input_tokens=cache_read,
        cache_write_tokens=cache_write,
        output_tokens=output_total,
        reasoning_tokens=reasoning,
        total_tokens=total_tokens,
        usage_status=usage_status,
        provider_family=family,
        billing_mode=b_mode,
        cost_usd=cost_usd,
        cost_status=cost_status,
        pricing_version=pricing_version,
        raw_usage=raw,
    )


def _utc_iso(ts: Optional[str] = None) -> str:
    if ts:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _compute_streaks(active_dates: set[date], today: date) -> tuple[int, int]:
    if not active_dates:
        return 0, 0
    ordered = sorted(active_dates)
    longest = 1
    run = 1
    for prev_d, cur_d in zip(ordered, ordered[1:]):
        if (cur_d - prev_d).days == 1:
            run += 1
            if run > longest:
                longest = run
        else:
            run = 1

    current = 0
    cursor = today if today in active_dates else (today - timedelta(days=1))
    if cursor in active_dates:
        while cursor in active_dates:
            current += 1
            cursor = cursor - timedelta(days=1)
    return current, longest


class UniversalUsageLedger:
    """Thread-safe durable SQLite ledger compatible with Core `usage_ledger`."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS usage_ledger (
                    attempt_id TEXT PRIMARY KEY,
                    subsystem TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    requested_model TEXT,
                    response_model TEXT,
                    billing_mode TEXT NOT NULL,
                    request_id TEXT,
                    started_at TEXT NOT NULL,
                    input_tokens INTEGER,
                    cached_input_tokens INTEGER,
                    output_tokens INTEGER,
                    cost_usd REAL,
                    cost_status TEXT NOT NULL,
                    pricing_version TEXT,
                    raw_usage_json TEXT,
                    cache_write_tokens INTEGER,
                    reasoning_tokens INTEGER,
                    total_tokens INTEGER,
                    usage_status TEXT NOT NULL DEFAULT 'unknown',
                    provider_family TEXT NOT NULL DEFAULT 'other',
                    source_origin TEXT NOT NULL DEFAULT 'mimi_native',
                    session_id TEXT,
                    run_id TEXT,
                    duration_ms REAL,
                    outcome TEXT
                )
                """
            )
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(usage_ledger)").fetchall()
            }
            additive: list[tuple[str, str]] = [
                ("cache_write_tokens", "INTEGER"),
                ("reasoning_tokens", "INTEGER"),
                ("total_tokens", "INTEGER"),
                ("usage_status", "TEXT NOT NULL DEFAULT 'unknown'"),
                ("provider_family", "TEXT NOT NULL DEFAULT 'other'"),
                ("source_origin", "TEXT NOT NULL DEFAULT 'mimi_native'"),
                ("session_id", "TEXT"),
                ("run_id", "TEXT"),
                ("duration_ms", "REAL"),
                ("outcome", "TEXT"),
            ]
            for col_name, col_def in additive:
                if col_name not in existing_cols:
                    self._conn.execute(f"ALTER TABLE usage_ledger ADD COLUMN {col_name} {col_def}")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_started_at ON usage_ledger(started_at)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_family ON usage_ledger(provider_family)")
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_usage_origin ON usage_ledger(source_origin)")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def record_call(
        self,
        *,
        attempt_id: str,
        subsystem: str,
        provider_id: str,
        requested_model: Optional[str] = None,
        response_model: Optional[str] = None,
        protocol: str = "",
        base_url: str = "",
        billing_mode: Optional[str] = None,
        request_id: Optional[str] = None,
        started_at: Optional[str] = None,
        raw_usage: Optional[Mapping[str, Any]] = None,
        estimated_bytes: Optional[int] = None,
        source_origin: str = "mimi_native",
        session_id: Optional[str] = None,
        run_id: Optional[str] = None,
        duration_ms: Optional[float] = None,
        outcome: str = "completed",
    ) -> tuple[bool, NormalizedUsage]:
        """Normalize and idempotently insert one model invocation into `usage_ledger`."""
        norm = normalize_usage(
            raw_usage,
            provider_id=provider_id,
            protocol=protocol,
            model_id=requested_model or response_model or "",
            base_url=base_url,
            billing_mode=billing_mode,
            estimated_bytes=estimated_bytes,
        )
        ts = _utc_iso(started_at)
        raw_json = json.dumps(norm.raw_usage, sort_keys=True, ensure_ascii=False, default=str)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO usage_ledger (
                    attempt_id, subsystem, provider, requested_model, response_model,
                    billing_mode, request_id, started_at, input_tokens, cached_input_tokens,
                    output_tokens, cost_usd, cost_status, pricing_version, raw_usage_json,
                    cache_write_tokens, reasoning_tokens, total_tokens, usage_status,
                    provider_family, source_origin, session_id, run_id, duration_ms, outcome
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt_id,
                    subsystem,
                    provider_id or "unknown",
                    requested_model,
                    response_model or requested_model,
                    norm.billing_mode,
                    request_id,
                    ts,
                    norm.input_tokens,
                    norm.cached_input_tokens,
                    norm.output_tokens,
                    norm.cost_usd,
                    norm.cost_status,
                    norm.pricing_version,
                    raw_json,
                    norm.cache_write_tokens,
                    norm.reasoning_tokens,
                    norm.total_tokens,
                    norm.usage_status,
                    norm.provider_family,
                    source_origin,
                    session_id,
                    run_id,
                    duration_ms,
                    outcome,
                ),
            )
            self._conn.commit()
            return (cur.rowcount > 0), norm

    def import_external_cli_records(
        self,
        source_tool: str,
        records: Iterable[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Import historical records from Codex / Claude Code / Gemini CLI cleanly separated from mimi_native."""
        tool = (source_tool or "").strip().lower()
        if tool not in ("codex", "claude_code", "gemini_cli"):
            raise ValueError(f"unsupported_external_source_tool:{source_tool}")
        default_provider = {
            "codex": ("openai-codex", "codex_responses"),
            "claude_code": ("anthropic", "anthropic_messages"),
            "gemini_cli": ("google", "gemini_generate"),
        }[tool]

        imported = 0
        skipped_duplicate = 0
        for idx, rec in enumerate(records):
            if not isinstance(rec, Mapping):
                continue
            ext_id = rec.get("id") or rec.get("attempt_id") or rec.get("request_id")
            started_at = rec.get("started_at") or rec.get("timestamp")
            raw_u = rec.get("usage") if isinstance(rec.get("usage"), Mapping) else rec
            model = str(rec.get("model") or rec.get("requested_model") or "")
            prov = str(rec.get("provider") or default_provider[0])
            proto = str(rec.get("protocol") or default_provider[1])
            if not ext_id:
                digest_src = json.dumps(
                    {"tool": tool, "started_at": started_at, "model": model, "usage": raw_u, "idx": idx if not started_at else None},
                    sort_keys=True,
                    ensure_ascii=False,
                    default=str,
                )
                ext_id = hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:24]
            attempt_id = f"ext:{tool}:{ext_id}"
            inserted, _ = self.record_call(
                attempt_id=attempt_id,
                subsystem=f"external:{tool}",
                provider_id=prov,
                requested_model=model or None,
                response_model=str(rec.get("response_model") or model) or None,
                protocol=proto,
                billing_mode=rec.get("billing_mode"),
                request_id=str(rec.get("request_id") or ext_id),
                started_at=str(started_at) if started_at else None,
                raw_usage=raw_u,
                source_origin="external_import",
                session_id=str(rec.get("session_id") or "") or None,
                run_id=str(rec.get("run_id") or "") or None,
                duration_ms=float(rec["duration_ms"]) if rec.get("duration_ms") is not None else None,
                outcome=str(rec.get("outcome") or "completed"),
            )
            if inserted:
                imported += 1
            else:
                skipped_duplicate += 1
        return {
            "source_tool": tool,
            "imported": imported,
            "skipped_duplicate": skipped_duplicate,
        }

    def aggregate_stats(
        self,
        *,
        include_external: bool = True,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Compute cross-provider universal token statistics directly from `usage_ledger`."""
        where = "" if include_external else "WHERE COALESCE(source_origin, 'mimi_native') != 'external_import'"
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT
                    attempt_id, subsystem, provider, requested_model, billing_mode,
                    started_at, input_tokens, cached_input_tokens, output_tokens,
                    cache_write_tokens, reasoning_tokens, total_tokens, usage_status,
                    provider_family, COALESCE(source_origin, 'mimi_native') AS source_origin,
                    cost_usd, cost_status, run_id, duration_ms
                FROM usage_ledger
                {where}
                """
            ).fetchall()

        lifetime_tokens = 0
        estimated_tokens = 0
        unknown_usage_calls = 0
        total_calls = len(rows)

        known_cost_usd = 0.0
        estimated_cost_usd = 0.0
        unknown_cost_calls = 0
        subscription_tokens = 0
        local_tokens = 0

        family_totals: dict[str, dict[str, int]] = {}
        subsystem_totals: dict[str, dict[str, int]] = {}
        origin_totals: dict[str, dict[str, int]] = {
            "mimi_native": {"tokens": 0, "calls": 0},
            "external_import": {"tokens": 0, "calls": 0},
        }
        daily_tokens: dict[str, int] = {}
        active_dates: set[date] = set()
        run_durations: dict[str, float] = {}

        for r in rows:
            u_status = r["usage_status"] or (
                "known" if (r["total_tokens"] is not None or (r["input_tokens"] is not None and r["output_tokens"] is not None)) else "unknown"
            )
            tot = r["total_tokens"]
            if tot is None and r["input_tokens"] is not None and r["output_tokens"] is not None:
                tot = int(r["input_tokens"]) + int(r["output_tokens"])
            tok_val = int(tot) if isinstance(tot, int) and tot >= 0 else 0

            if u_status == "known":
                lifetime_tokens += tok_val
            elif u_status == "estimated":
                estimated_tokens += tok_val
            else:
                unknown_usage_calls += 1

            c_status = r["cost_status"] or "unknown"
            c_usd = r["cost_usd"]
            if c_status == "known" and isinstance(c_usd, (int, float)):
                known_cost_usd += float(c_usd)
            elif c_status == "estimated" and isinstance(c_usd, (int, float)):
                estimated_cost_usd += float(c_usd)
            else:
                unknown_cost_calls += 1

            fam = r["provider_family"] or classify_provider_family(r["provider"] or "", model_id=r["requested_model"] or "")
            fb = family_totals.setdefault(fam, {"tokens": 0, "calls": 0})
            if u_status == "known":
                fb["tokens"] += tok_val
            fb["calls"] += 1

            if r["billing_mode"] == "subscription" and u_status == "known":
                subscription_tokens += tok_val
            if fam == "local" and u_status == "known":
                local_tokens += tok_val

            sub = r["subsystem"] or "unknown"
            sb = subsystem_totals.setdefault(sub, {"tokens": 0, "calls": 0})
            if u_status == "known":
                sb["tokens"] += tok_val
            sb["calls"] += 1

            origin = r["source_origin"] if r["source_origin"] == "external_import" else "mimi_native"
            origin_totals[origin]["calls"] += 1
            if u_status == "known":
                origin_totals[origin]["tokens"] += tok_val

            started = r["started_at"] or ""
            if len(started) >= 10:
                day_str = started[:10]
                try:
                    active_dates.add(date.fromisoformat(day_str))
                except ValueError:
                    pass
                if u_status == "known":
                    daily_tokens[day_str] = daily_tokens.get(day_str, 0) + tok_val

            dur = r["duration_ms"]
            if isinstance(dur, (int, float)) and math.isfinite(dur) and dur > 0:
                task_key = r["run_id"] or r["attempt_id"]
                run_durations[task_key] = run_durations.get(task_key, 0.0) + float(dur)

        denom = lifetime_tokens if lifetime_tokens > 0 else 1
        by_provider = []
        for fam, counts in sorted(family_totals.items(), key=lambda kv: (-kv[1]["tokens"], -kv[1]["calls"], kv[0])):
            zh_lbl, en_lbl = PROVIDER_FAMILY_LABELS.get(fam, (fam, fam))
            pct = round((counts["tokens"] * 100.0) / denom, 1) if lifetime_tokens > 0 else 0.0
            by_provider.append(
                {
                    "family": fam,
                    "label_zh": zh_lbl,
                    "label_en": en_lbl,
                    "tokens": counts["tokens"],
                    "share_pct": pct,
                    "calls": counts["calls"],
                }
            )

        peak_date: Optional[str] = None
        peak_tokens = 0
        for d_str, d_tok in daily_tokens.items():
            if d_tok > peak_tokens:
                peak_tokens = d_tok
                peak_date = d_str

        ref_today = (now or datetime.now(timezone.utc)).date()
        cur_streak, max_streak = _compute_streaks(active_dates, ref_today)
        longest_ms = max(run_durations.values()) if run_durations else 0.0

        return {
            "lifetime_tokens": lifetime_tokens,
            "estimated_tokens": estimated_tokens,
            "unknown_usage_calls": unknown_usage_calls,
            "total_calls": total_calls,
            "by_provider": by_provider,
            "by_subsystem": subsystem_totals,
            "by_source_origin": origin_totals,
            "peak_daily_tokens": peak_tokens,
            "peak_daily_date": peak_date,
            "longest_task_duration_ms": round(longest_ms, 2),
            "current_streak_days": cur_streak,
            "longest_streak_days": max_streak,
            "cost_summary": {
                "known_cost_usd": round(known_cost_usd, 6),
                "estimated_cost_usd": round(estimated_cost_usd, 6),
                "unknown_cost_calls": unknown_cost_calls,
                "subscription_tokens": subscription_tokens,
                "local_tokens": local_tokens,
            },
            "include_external": include_external,
            "honesty_note": "不同模型的 Token 可进行数量汇总，但不代表等量的计算资源消耗。",
            "honesty_note_en": "Token counts across different models can be summed numerically, but do not represent equivalent compute cost.",
        }
