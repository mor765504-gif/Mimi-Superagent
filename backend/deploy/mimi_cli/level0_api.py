"""NS03 Level-0 API: programmatic task/session creation, SSE framing, idempotency, grant scoping & metering."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import threading
from typing import Any, Callable, Iterator
import uuid

from .native_service_registry import (
    GrantManager,
    NativeServiceRegistry,
    ServiceRegistryError,
)


class Level0APIError(RuntimeError):
    """Base error for Level-0 programmatic API."""
    status_code: int = 400
    code: str = "LEVEL0_API_ERROR"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class SessionNotFoundError(Level0APIError):
    status_code = 404
    code = "SESSION_NOT_FOUND"


class TaskNotFoundError(Level0APIError):
    status_code = 404
    code = "TASK_NOT_FOUND"


class SessionAccessDeniedError(Level0APIError):
    status_code = 403
    code = "SESSION_ACCESS_DENIED"


class IdempotencyConflictError(Level0APIError):
    status_code = 409
    code = "IDEMPOTENCY_KEY_CONFLICT"


class ServiceScopeDeniedError(Level0APIError):
    status_code = 403
    code = "SERVICE_NOT_IN_SESSION_SCOPE"


class BudgetExceededError(Level0APIError):
    status_code = 402
    code = "SESSION_BUDGET_EXCEEDED"


_SENSITIVE_KEY_TOKENS = (
    "secret", "token", "password", "passwd", "api_key", "apikey",
    "credential", "authorization", "cookie", "private_key", "pan", "cvv", "pin",
)


def _redact_payload(value: Any, *, depth: int = 0) -> Any:
    """Strip secrets/credentials before emitting SSE frames or storing receipts."""
    if depth > 6:
        return "[...]"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return [_redact_payload(v, depth=depth + 1) for v in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            low = key_str.lower()
            if (
                not low.endswith("_ref")
                and not low.endswith("_ref_id")
                and any(tok in low for tok in _SENSITIVE_KEY_TOKENS)
            ):
                out[key_str] = "[REDACTED]"
            else:
                out[key_str] = _redact_payload(v, depth=depth + 1)
        return out
    return str(value)


def _canonical_request_hash(service_id: str, action: str, params: dict | None, discover_only: bool) -> str:
    body = {
        "service_id": service_id,
        "action": action,
        "params": params or {},
        "discover_only": bool(discover_only),
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def format_sse_frame(event: dict[str, Any]) -> str:
    """Format a Level-0 event dictionary as a wire-valid SSE frame."""
    event_id = str(event["event_id"])
    event_type = str(event["event_type"])
    safe_payload = _redact_payload(event)
    data_json = json.dumps(safe_payload, ensure_ascii=False, separators=(",", ":"))
    return f"id: {event_id}\nevent: {event_type}\ndata: {data_json}\n\n"


@dataclass
class Level0Session:
    session_id: str
    principal: str
    profile: str = "default"
    client_mode: str = "byok"  # 'byok' | 'self_hosted' | 'hosted_api'
    budget_usd: float | None = None
    spent_usd: float = 0.0
    allowed_services: frozenset[str] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    status: str = "active"
    next_seq: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Level0Task:
    task_id: str
    session_id: str
    principal: str
    service_id: str
    action: str
    discover_only: bool
    grant_id: str | None
    idempotency_key: str | None
    request_hash: str
    status: str  # 'created' | 'completed' | 'wait_auth' | 'failed' | 'cancelled'
    result: dict[str, Any] | None = None
    receipt: dict[str, Any] | None = None
    error: str | None = None
    created_at: str = ""
    updated_at: str = ""


CLIENT_MODES = ("byok", "self_hosted", "hosted_api")


class Level0APIService:
    """Programmatic Level-0 API controller reusing NativeServiceRegistry & GrantManager."""

    def __init__(
        self,
        registry: NativeServiceRegistry | None = None,
        *,
        grant_manager: GrantManager | None = None,
        metering_service: Any | None = None,
        clock: Callable[[], datetime] | None = None,
    ):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.grant_manager = grant_manager or (registry.grants if registry is not None else GrantManager(clock=self._clock))
        self.registry = registry or NativeServiceRegistry(grant_manager=self.grant_manager, clock=self._clock)
        self.metering_service = metering_service
        self._lock = threading.RLock()
        self._sessions: dict[str, Level0Session] = {}
        self._tasks: dict[str, Level0Task] = {}
        self._idempotency: dict[tuple[str, str, str], str] = {}  # (principal, session_id, idem_key) -> task_id
        self._usage_by_task: dict[str, dict[str, Any]] = {}
        self._usage_by_idem: dict[str, dict[str, Any]] = {}

    def _now_iso(self) -> str:
        return self._clock().isoformat()

    def _emit(self, session: Level0Session, event_type: str, data: dict[str, Any]) -> dict[str, Any]:
        session.next_seq += 1
        event = {
            "seq": session.next_seq,
            "event_id": f"{session.session_id}:{session.next_seq}",
            "event_type": event_type,
            "session_id": session.session_id,
            "timestamp": self._now_iso(),
            "payload": _redact_payload(data),
        }
        session.events.append(event)
        return event

    def _require_session(self, session_id: str, *, principal: str) -> Level0Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise SessionNotFoundError(f"unknown_session:{session_id}")
        if session.principal != principal:
            raise SessionAccessDeniedError("cross_user_session_access_denied")
        return session

    def create_session(
        self,
        principal: str,
        *,
        profile: str = "default",
        client_mode: str = "byok",
        budget_usd: float | None = None,
        allowed_services: list[str] | tuple[str, ...] | set[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(principal, str) or not principal.strip():
            raise Level0APIError("principal_required", code="INVALID_PRINCIPAL")
        if client_mode not in CLIENT_MODES:
            raise Level0APIError(f"invalid_client_mode:{client_mode}", code="INVALID_CLIENT_MODE")
        if budget_usd is not None and (isinstance(budget_usd, bool) or not isinstance(budget_usd, (int, float)) or budget_usd < 0):
            raise Level0APIError("budget_usd_must_be_nonnegative", code="INVALID_BUDGET")

        allowed_set = frozenset(allowed_services) if allowed_services is not None else None
        sid = f"l0s-{uuid.uuid4().hex[:12]}"
        now = self._now_iso()
        with self._lock:
            session = Level0Session(
                session_id=sid,
                principal=principal.strip(),
                profile=profile,
                client_mode=client_mode,
                budget_usd=float(budget_usd) if budget_usd is not None else None,
                allowed_services=allowed_set,
                metadata=_redact_payload(dict(metadata or {})),
                created_at=now,
            )
            self._sessions[sid] = session
            self._emit(session, "session.created", {
                "principal": session.principal,
                "profile": session.profile,
                "client_mode": session.client_mode,
                "budget_usd": session.budget_usd,
                "self_hosted_purchase_required": False,
            })
            return self._session_view(session)

    def _session_view(self, session: Level0Session) -> dict[str, Any]:
        return {
            "session_id": session.session_id,
            "principal": session.principal,
            "profile": session.profile,
            "client_mode": session.client_mode,
            "budget_usd": session.budget_usd,
            "spent_usd": round(session.spent_usd, 8),
            "allowed_services": sorted(session.allowed_services) if session.allowed_services is not None else None,
            "status": session.status,
            "created_at": session.created_at,
            "last_seq": session.next_seq,
        }

    def _task_view(self, task: Level0Task, *, idempotent_replay: bool = False) -> dict[str, Any]:
        return {
            "task_id": task.task_id,
            "session_id": task.session_id,
            "principal": task.principal,
            "service_id": task.service_id,
            "action": task.action,
            "discover_only": task.discover_only,
            "grant_id": task.grant_id,
            "idempotency_key": task.idempotency_key,
            "status": task.status,
            "result": task.result,
            "receipt": task.receipt,
            "error": task.error,
            "idempotent_replay": idempotent_replay,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
        }

    def create_task(
        self,
        session_id: str,
        *,
        principal: str,
        service_id: str,
        action: str = "discover",
        params: dict[str, Any] | None = None,
        grant_id: str | None = None,
        idempotency_key: str | None = None,
        discover_only: bool = False,
        adapter: Callable[..., dict[str, Any]] | None = None,
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal)
            req_hash = _canonical_request_hash(service_id, action, params, discover_only)

            if idempotency_key is not None:
                if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                    raise Level0APIError("idempotency_key_invalid", code="INVALID_IDEMPOTENCY_KEY")
                idem_key = idempotency_key.strip()
                existing_tid = self._idempotency.get((principal, session_id, idem_key))
                if existing_tid is not None:
                    existing = self._tasks[existing_tid]
                    if existing.request_hash != req_hash:
                        raise IdempotencyConflictError(
                            f"idempotency_key_conflict:{idem_key}"
                        )
                    return self._task_view(existing, idempotent_replay=True)
            else:
                idem_key = None

            if session.allowed_services is not None and service_id not in session.allowed_services:
                raise ServiceScopeDeniedError(
                    f"service_not_allowed_in_session:{service_id}"
                )

            if session.budget_usd is not None and session.spent_usd >= session.budget_usd:
                raise BudgetExceededError("session_budget_exhausted")

            tid = f"l0t-{uuid.uuid4().hex[:12]}"
            now = self._now_iso()
            task = Level0Task(
                task_id=tid,
                session_id=session_id,
                principal=principal,
                service_id=service_id,
                action=action,
                discover_only=discover_only,
                grant_id=grant_id,
                idempotency_key=idem_key,
                request_hash=req_hash,
                status="created",
                created_at=now,
                updated_at=now,
            )
            self._tasks[tid] = task
            if idem_key is not None:
                self._idempotency[(principal, session_id, idem_key)] = tid

            self._emit(session, "task.created", {
                "task_id": tid,
                "service_id": service_id,
                "action": action,
                "discover_only": discover_only,
                "idempotency_key": idem_key,
            })

            if discover_only:
                discovery = self.registry.discover_tools(service_id, principal=principal)
                task.status = "completed"
                task.result = discovery
                task.receipt = {
                    "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                    "mode": "discover_only",
                    "service_id": service_id,
                    "grant_required": False,
                }
                task.updated_at = self._now_iso()
                self._emit(session, "task.routed", {"task_id": tid, "mode": "discover_only", "service_id": service_id})
                self._emit(session, "task.completed", {"task_id": tid, "status": "completed", "receipt": task.receipt})
            else:
                try:
                    exec_res = self.registry.execute_action(
                        service_id,
                        action,
                        params or {},
                        principal=principal,
                        grant_id=grant_id,
                        adapter=adapter,
                    )
                except ServiceRegistryError as exc:
                    task.status = "failed"
                    task.error = str(exc)
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.failed", {
                        "task_id": tid,
                        "service_id": service_id,
                        "action": action,
                        "error": str(exc),
                        "error_type": type(exc).__name__,
                    })
                    raise

                self._emit(session, "task.routed", {
                    "task_id": tid,
                    "service_id": service_id,
                    "action": action,
                    "provenance": exec_res.provenance,
                    "is_official": exec_res.is_official,
                })
                if exec_res.status == "WAIT_AUTH":
                    task.status = "wait_auth"
                    task.result = exec_res.to_dict()
                    task.receipt = {
                        "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                        "effect_status": "WAIT_AUTH",
                        "manual_fallback_url": exec_res.manual_fallback_url,
                    }
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.auth_required", {
                        "task_id": tid,
                        "service_id": service_id,
                        "auth_state": exec_res.auth_state,
                        "manual_fallback_url": exec_res.manual_fallback_url,
                    })
                elif exec_res.status == "OK":
                    task.status = "completed"
                    task.result = exec_res.to_dict()
                    task.receipt = {
                        "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                        "effect_status": "executed",
                        "service_id": service_id,
                        "action": action,
                        "grant_id": grant_id,
                        "provenance": exec_res.provenance,
                        "is_official": exec_res.is_official,
                    }
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.delta", {"task_id": tid, "data": exec_res.data})
                    self._emit(session, "task.receipt", {"task_id": tid, "receipt": task.receipt})
                    self._emit(session, "task.completed", {"task_id": tid, "status": "completed"})
                else:
                    task.status = "wait_auth" if exec_res.auth_state == "WAIT_AUTH" else "completed"
                    task.result = exec_res.to_dict()
                    task.receipt = {
                        "receipt_id": f"rcpt-{uuid.uuid4().hex[:10]}",
                        "effect_status": exec_res.status,
                        "service_id": service_id,
                        "action": action,
                    }
                    task.updated_at = self._now_iso()
                    self._emit(session, "task.receipt", {"task_id": tid, "receipt": task.receipt})
                    self._emit(session, "task.completed", {"task_id": tid, "status": exec_res.status})

            if usage is not None:
                self.record_usage(
                    session_id,
                    tid,
                    principal=principal,
                    prompt_tokens=usage.get("prompt_tokens", 0),
                    completion_tokens=usage.get("completion_tokens", 0),
                    tool_calls=usage.get("tool_calls", 1),
                    cost_usd=usage.get("cost_usd"),
                    billing_mode=usage.get("billing_mode", session.client_mode),
                    idempotency_key=idem_key or tid,
                )

            return self._task_view(task, idempotent_replay=False)

    def get_task(self, task_id: str, *, principal: str) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"unknown_task:{task_id}")
            if task.principal != principal:
                raise SessionAccessDeniedError("cross_user_task_access_denied")
            return self._task_view(task)

    def cancel_task(self, task_id: str, *, principal: str) -> dict[str, Any]:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"unknown_task:{task_id}")
            if task.principal != principal:
                raise SessionAccessDeniedError("cross_user_task_access_denied")
            session = self._sessions[task.session_id]
            if task.status in ("completed", "failed", "cancelled"):
                return self._task_view(task)
            task.status = "cancelled"
            task.updated_at = self._now_iso()
            self._emit(session, "task.cancelled", {"task_id": task.task_id, "service_id": task.service_id})
            return self._task_view(task)

    def resume_session(self, session_id: str, *, principal: str, after_seq: int = 0) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal)
            events = [e for e in session.events if e["seq"] > after_seq]
            tasks = [self._task_view(t) for t in self._tasks.values() if t.session_id == session_id]
            return {
                "session": self._session_view(session),
                "tasks": tasks,
                "events": events,
                "last_seq": session.next_seq,
            }

    def stream_events(self, session_id: str, *, principal: str, after_seq: int = 0) -> Iterator[str]:
        with self._lock:
            session = self._require_session(session_id, principal=principal)
            events = [dict(e) for e in session.events if e["seq"] > after_seq]
        for event in events:
            yield format_sse_frame(event)

    def record_usage(
        self,
        session_id: str,
        task_id: str,
        *,
        principal: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        tool_calls: int = 1,
        cost_usd: float | None = None,
        billing_mode: str = "byok",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal)
            dedup_key = f"{session_id}:{idempotency_key or task_id}"
            if dedup_key in self._usage_by_idem:
                return dict(self._usage_by_idem[dedup_key], idempotent_replay=True)

            if cost_usd is not None and (isinstance(cost_usd, bool) or not isinstance(cost_usd, (int, float)) or cost_usd < 0):
                raise Level0APIError("cost_usd_invalid", code="INVALID_COST")

            # BYOK / self_hosted client modes do NOT deduct hosted budget unless explicitly configured
            effective_cost = float(cost_usd) if cost_usd is not None else None
            cost_status = "known" if effective_cost is not None else "unknown"
            deducted = 0.0
            if effective_cost is not None and billing_mode == "hosted_api":
                if session.budget_usd is not None and session.spent_usd + effective_cost > session.budget_usd:
                    raise BudgetExceededError("session_budget_exceeded_on_metering")
                session.spent_usd = round(session.spent_usd + effective_cost, 8)
                deducted = effective_cost

            record = {
                "task_id": task_id,
                "session_id": session_id,
                "principal": principal,
                "billing_mode": billing_mode,
                "prompt_tokens": int(prompt_tokens),
                "completion_tokens": int(completion_tokens),
                "total_tokens": int(prompt_tokens) + int(completion_tokens),
                "tool_calls": int(tool_calls),
                "cost_usd": effective_cost,
                "cost_status": cost_status,
                "deducted_usd": deducted,
                "idempotent_replay": False,
                "recorded_at": self._now_iso(),
            }
            self._usage_by_task[task_id] = record
            self._usage_by_idem[dedup_key] = record
            self._emit(session, "metering.recorded", record)
            return dict(record)

    def get_metering_summary(self, session_id: str, *, principal: str) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id, principal=principal)
            records = [r for r in self._usage_by_task.values() if r["session_id"] == session_id]
            known_costs = [r["cost_usd"] for r in records if r["cost_usd"] is not None]
            return {
                "session_id": session_id,
                "client_mode": session.client_mode,
                "budget_usd": session.budget_usd,
                "spent_usd": round(session.spent_usd, 8),
                "total_prompt_tokens": sum(r["prompt_tokens"] for r in records),
                "total_completion_tokens": sum(r["completion_tokens"] for r in records),
                "total_tokens": sum(r["total_tokens"] for r in records),
                "total_tool_calls": sum(r["tool_calls"] for r in records),
                "known_cost_usd": round(sum(known_costs), 8) if known_costs else None,
                "unknown_cost_tasks": sum(1 for r in records if r["cost_usd"] is None),
                "records": list(records),
                "billing_note": "self_hosted_and_byok_no_forced_purchase",
            }
