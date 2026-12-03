"""NS01-NS02 Canonical Native Service Registry, Channel Separation & MGRS G09 Grant Enforcement."""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
from typing import Any, Callable
import urllib.error
import urllib.request
import uuid


PROVENANCES = ("official_mcp", "official_sdk", "community_mcp", "unverified_candidate", "excluded")
INCREMENTAL_RECORD_ORIGIN = "v18_incremental_20261203"
_PAYMENT_BOUNDARY = "isolated_payment_gateway"
_DELIVERY_BOUNDARY = "deferred_investigation"
TIERS = ("A", "B", "C", "D", "E", "EXCLUDED")
DISPOSITION_CATEGORIES = (
    "APPLICABLE_LOCAL_OR_ANONYMOUS",
    "APPLICABLE_WAIT_AUTH",
    "CHANNEL_ONLY",
    "HARD_EXCLUDED",
    "INVESTIGATION_PENDING",
)

DISCOVERY_STATES = ("CANDIDATE", "CATALOGED", "TOOLS_DISCOVERED", "EXCLUDED")
AUTH_STATES = (
    "UNCONFIGURED",
    "WAIT_AUTH",
    "AUTH_REQUIRED",
    "AUTHORIZED",
    "EXPIRED",
    "REVOKED",
    "NOT_REQUIRED",
    "DENIED",
)
PROBE_STATES = ("NOT_PROBED", "PROBED_OK", "PROBE_FAILED", "UNSUPPORTED")
READBACK_STATES = ("NOT_VERIFIED", "READBACK_OK", "READBACK_FAILED", "STALE")

CHANNEL_ROLES = (
    "channel_only",
    "native_channel",
    "api_consumer_channel",
    "optional_org_channel_and_service",
)

EXCLUDED_ROLES = frozenset({
    "channel_only",
    "private_social_excluded",
    "financial_excluded",
    "financial_public_info_deferred",
    "model_backend",
    "reference_adapter",
})

HARD_EXCLUDED_PRIVATE_SOCIAL = frozenset({"qzone", "tantan", "momo"})
HARD_EXCLUDED_FINANCIAL = frozenset({
    "icbc", "icbc_hq", "icbc_sz_life", "icbc_asia",
    "cmb", "cmb_life", "alipay_personal_finance",
    "xiaoyuan_anxinfu", "tencent_licaotong", "cqrcb",
})
CHANNEL_ONLY_IDS = frozenset({"wechat", "qq", "telegram", "whatsapp", "line", "discord"})


class ServiceRegistryError(RuntimeError):
    code: str = "SERVICE_REGISTRY_ERROR"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class ServiceNotFoundError(ServiceRegistryError):
    code = "SERVICE_NOT_FOUND"


class ServiceExcludedError(PermissionError, ServiceRegistryError):
    code = "SERVICE_HARD_EXCLUDED"


class ChannelHistoryAccessDenied(PermissionError, ServiceRegistryError):
    code = "CHANNEL_PRIVATE_HISTORY_FORBIDDEN"


class GrantRequiredError(PermissionError, ServiceRegistryError):
    """MGRS G09: execution requires an explicit valid grant."""
    code = "MGRS_G09_GRANT_REQUIRED"


class GrantRevokedError(PermissionError, ServiceRegistryError):
    code = "GRANT_REVOKED"


class GrantExpiredError(PermissionError, ServiceRegistryError):
    code = "GRANT_EXPIRED"


class GrantExhaustedError(PermissionError, ServiceRegistryError):
    code = "GRANT_EXHAUSTED"


class GrantScopeError(PermissionError, ServiceRegistryError):
    code = "GRANT_SCOPE_MISMATCH"


class GrantIsolationError(PermissionError, ServiceRegistryError):
    code = "GRANT_CROSS_USER_ISOLATION"


class UnsupportedServiceActionError(ServiceRegistryError):
    code = "UNSUPPORTED_SERVICE_ACTION"


class InvalidActionParamsError(ValueError, ServiceRegistryError):
    code = "INVALID_ACTION_PARAMS"


CHANNEL_REGISTRY_RECORDS: tuple[dict[str, Any], ...] = (
    {"channel_id": "wechat", "name": "微信", "role": "channel_only", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": False},
    {"channel_id": "qq", "name": "QQ", "role": "channel_only", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": False},
    {"channel_id": "telegram", "name": "Telegram", "role": "channel_only", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": False},
    {"channel_id": "whatsapp", "name": "WhatsApp", "role": "channel_only", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": False},
    {"channel_id": "line", "name": "LINE", "role": "channel_only", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": False},
    {"channel_id": "discord", "name": "Discord", "role": "channel_only", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": False},
    {"channel_id": "mimi_web_app", "name": "秘秘 Web / App", "role": "native_channel", "status": "existing_product_surface_not_retested", "private_history_readable": False, "service_executable": False},
    {"channel_id": "api_consumer_surface", "name": "API 调用方自有界面", "role": "api_consumer_channel", "status": "target_architecture", "private_history_readable": False, "service_executable": False},
    {"channel_id": "wecom", "name": "企业微信", "role": "optional_org_channel_and_service", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": True, "linked_service_id": "wecom"},
    {"channel_id": "feishu", "name": "飞书/Lark", "role": "optional_org_channel_and_service", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": True, "linked_service_id": "feishu"},
    {"channel_id": "dingtalk", "name": "钉钉", "role": "optional_org_channel_and_service", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": True, "linked_service_id": "dingtalk"},
    {"channel_id": "slack", "name": "Slack", "role": "optional_org_channel_and_service", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": True, "linked_service_id": "slack"},
    {"channel_id": "microsoft_teams", "name": "Microsoft Teams", "role": "optional_org_channel_and_service", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": True, "linked_service_id": "microsoft_work_iq"},
    {"channel_id": "google_chat", "name": "Google Chat", "role": "optional_org_channel_and_service", "status": "candidate_not_integrated", "private_history_readable": False, "service_executable": True, "linked_service_id": "google_chat"},
)


class ChannelRegistry:
    """Strictly separate interactive channel projection (never a second DB or private history reader)."""

    def __init__(self, records: tuple[dict[str, Any], ...] = CHANNEL_REGISTRY_RECORDS):
        self._by_id = {r["channel_id"]: dict(r) for r in records}
        self._by_name = {r["name"]: r["channel_id"] for r in records}

    def list_channels(self, *, role: str | None = None) -> list[dict[str, Any]]:
        rows = [dict(r) for r in self._by_id.values()]
        if role is not None:
            if role not in CHANNEL_ROLES:
                raise ValueError(f"invalid_channel_role:{role}")
            rows = [r for r in rows if r["role"] == role]
        return rows

    def get_channel(self, channel_id_or_name: str) -> dict[str, Any]:
        cid = self._by_name.get(channel_id_or_name, channel_id_or_name)
        rec = self._by_id.get(cid)
        if rec is None:
            raise ServiceNotFoundError(f"unknown_channel:{channel_id_or_name}")
        return dict(rec)

    def is_channel_only(self, channel_id_or_name: str) -> bool:
        cid = self._by_name.get(channel_id_or_name, channel_id_or_name)
        rec = self._by_id.get(cid)
        return bool(rec and rec["role"] == "channel_only")

    def read_private_history(self, channel_id_or_name: str, **_kwargs: Any) -> None:
        """Private social/chat history, contacts, and moments are NEVER readable as a service."""
        raise ChannelHistoryAccessDenied(
            f"private_chat_history_and_contacts_forbidden:{channel_id_or_name}"
        )

    def simulate_private_social_action(self, channel_id_or_name: str, **_kwargs: Any) -> None:
        raise ChannelHistoryAccessDenied(
            f"private_social_automation_forbidden:{channel_id_or_name}"
        )

    def deliver_delegation(
        self,
        channel_id_or_name: str,
        *,
        principal: str,
        message: str,
        receipt_ref: str | None = None,
    ) -> dict[str, Any]:
        """Deliver only user-initiated delegation or receipt via channel (never read private history)."""
        rec = self.get_channel(channel_id_or_name)
        if not principal or not isinstance(message, str) or not message.strip():
            raise InvalidActionParamsError("principal_and_nonempty_message_required")
        return {
            "status": "QUEUED_CHANNEL_DELIVERY",
            "channel_id": rec["channel_id"],
            "role": rec["role"],
            "principal": principal,
            "receipt_ref": receipt_ref,
            "private_history_accessed": False,
        }


# NS02 Vertical Contracts: request schema, auth requirements, risk tier & provenance.
VERTICAL_ACTION_CONTRACTS: dict[str, dict[str, Any]] = {
    "zhihu": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "manual_fallback_url": "mimi://settings/connections/zhihu",
        "actions": {
            "search_site": {"risk_tier": "E0", "auth_required": True, "required": ("query",), "optional": ("limit",)},
            "search_web": {"risk_tier": "E0", "auth_required": True, "required": ("query",), "optional": ("limit",)},
            "hot_list": {"risk_tier": "E0", "auth_required": True, "required": (), "optional": ("limit", "category")},
            "direct_answer": {"risk_tier": "E0", "auth_required": True, "required": ("query",), "optional": ("context",)},
        },
        "unsupported_actions": (),
    },
    "alibaba_1688": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": False,
        "manual_fallback_url": "mimi://settings/connections/alibaba_1688",
        "actions": {
            "search_products": {"risk_tier": "E0", "auth_required": False, "required": ("query",), "optional": ("page", "limit", "region")},
            "cart_view": {"risk_tier": "E1", "auth_required": True, "required": (), "optional": ()},
            "order_read": {"risk_tier": "E1", "auth_required": True, "required": (), "optional": ("order_id",)},
        },
        "unsupported_actions": ("autonomous_checkout",),
    },
    "shopify_shop": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": False,
        "manual_fallback_url": "mimi://settings/connections/shopify_shop",
        "actions": {
            "search_catalog": {"risk_tier": "E0", "auth_required": False, "required": ("query",), "optional": ("limit", "currency", "country")},
            "product_details": {"risk_tier": "E0", "auth_required": False, "required": ("product_id",), "optional": ()},
            "cart_manage": {"risk_tier": "E2", "auth_required": True, "required": ("action",), "optional": ("cart_id", "variant_id", "quantity")},
        },
        "unsupported_actions": (),
    },
    "tencent_docs": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "manual_fallback_url": "mimi://settings/connections/tencent_docs",
        "actions": {
            "search_docs": {"risk_tier": "E0", "auth_required": True, "required": ("query",), "optional": ("limit",)},
            "read_doc": {"risk_tier": "E0", "auth_required": True, "required": ("doc_id",), "optional": ()},
            "create_doc": {"risk_tier": "E2", "auth_required": True, "required": ("title",), "optional": ("content",)},
        },
        "unsupported_actions": (),
    },
    "feishu": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "manual_fallback_url": "mimi://settings/connections/feishu",
        "actions": {
            "list_messages": {"risk_tier": "E0", "auth_required": True, "required": ("chat_id",), "optional": ("limit",)},
            "search_docs": {"risk_tier": "E0", "auth_required": True, "required": ("query",), "optional": ("limit",)},
            "create_task": {"risk_tier": "E2", "auth_required": True, "required": ("summary",), "optional": ("due_at", "assignee")},
            "send_message": {"risk_tier": "E2", "auth_required": True, "required": ("receive_id", "content"), "optional": ("msg_type",)},
        },
        # Explicitly documented in official lark-openapi-mcp README as unsupported
        "unsupported_actions": ("direct_doc_edit", "file_upload", "file_download"),
    },
    "github": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "manual_fallback_url": "mimi://settings/connections/github",
        "actions": {
            "search_repos": {"risk_tier": "E0", "auth_required": True, "required": ("query",), "optional": ("limit",)},
            "get_issue": {"risk_tier": "E0", "auth_required": True, "required": ("owner", "repo", "issue_number"), "optional": ()},
            "get_pr": {"risk_tier": "E0", "auth_required": True, "required": ("owner", "repo", "pull_number"), "optional": ()},
            "list_checks": {"risk_tier": "E0", "auth_required": True, "required": ("owner", "repo", "ref"), "optional": ()},
        },
        "unsupported_actions": (),
    },
    "amap": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "commercial_terms_required": True,
        "manual_fallback_url": "mimi://settings/connections/amap",
        "actions": {
            "search_poi": {"risk_tier": "E0", "auth_required": True, "required": ("keywords",), "optional": ("city", "limit")},
            "route_plan": {"risk_tier": "E0", "auth_required": True, "required": ("origin", "destination"), "optional": ("mode",)},
            "weather_now": {"risk_tier": "E0", "auth_required": True, "required": ("city",), "optional": ()},
            "ride_hailing_partner": {
                "risk_tier": "E2", "auth_required": True, "commercial_terms_required": True,
                "required": ("origin", "destination"), "optional": ("ride_type",),
            },
        },
        "unsupported_actions": (),
    },
    "didi": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "manual_fallback_url": "https://mcp.didichuxing.com/",
        "actions": {
            "estimate": {
                "risk_tier": "E0", "auth_required": True, "access_tier": "beta",
                "execution_mode": "read_only",
                "required": ("origin", "destination"), "optional": ("ride_type",),
            },
            "official_deep_link": {
                "risk_tier": "E0", "auth_required": True, "access_tier": "beta",
                "execution_mode": "user_handoff",
                "required": ("origin", "destination"), "optional": ("ride_type",),
            },
            "ride_dispatch": {
                "risk_tier": "E2", "auth_required": True, "access_tier": "pro",
                "required": ("origin", "destination", "estimate_id"), "optional": ("ride_type",),
            },
            "ride_cancel": {
                "risk_tier": "E2", "auth_required": True, "access_tier": "pro",
                "required": ("order_id",), "optional": ("reason",),
            },
            "driver_contact": {
                "risk_tier": "E2", "auth_required": True, "access_tier": "pro",
                "required": ("order_id",), "optional": (),
            },
        },
        "unsupported_actions": (),
    },
    "tencent_maps": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "manual_fallback_url": "mimi://settings/connections/tencent_maps",
        "actions": {
            "search_poi": {"risk_tier": "E0", "auth_required": True, "required": ("keywords",), "optional": ("region", "city", "limit")},
            "route_plan": {"risk_tier": "E0", "auth_required": True, "required": ("origin", "destination"), "optional": ("mode",)},
            "geocode": {"risk_tier": "E0", "auth_required": True, "required": ("address",), "optional": ("region",)},
            "weather_now": {"risk_tier": "E0", "auth_required": True, "required": ("city",), "optional": ()},
        },
        "unsupported_actions": (),
    },
    "google_maps": {
        "provenance": "official_mcp",
        "is_official": True,
        "auth_required": True,
        "manual_fallback_url": "mimi://settings/connections/google_maps",
        "actions": {
            "search_places": {"risk_tier": "E0", "auth_required": True, "required": ("query",), "optional": ("location", "radius_m")},
            "compute_routes": {"risk_tier": "E0", "auth_required": True, "required": ("origin", "destination"), "optional": ("travel_mode",)},
            "weather_info": {"risk_tier": "E0", "auth_required": True, "required": ("location",), "optional": ()},
        },
        "unsupported_actions": (),
    },
    "train_12306": {
        "provenance": "community_mcp",
        "is_official": False,
        "auth_required": False,
        "manual_fallback_url": "mimi://settings/connections/train_12306",
        "actions": {
            "query_tickets": {"risk_tier": "E0", "auth_required": False, "required": ("from_station", "to_station", "date"), "optional": ("train_type",)},
            "query_stations": {"risk_tier": "E0", "auth_required": False, "required": ("query",), "optional": ()},
            "query_transfers": {"risk_tier": "E0", "auth_required": False, "required": ("from_station", "to_station", "date"), "optional": ()},
        },
        # Third-party read-only MCP; never claims official ticket purchasing
        "unsupported_actions": ("purchase_ticket", "cancel_ticket"),
    },
}


@dataclass
class OrthogonalState:
    discovery_state: str = "CANDIDATE"
    auth_state: str = "UNCONFIGURED"
    probe_state: str = "NOT_PROBED"
    readback_state: str = "NOT_VERIFIED"
    official_mcp_verified: bool = False
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "discovery_state": self.discovery_state,
            "auth_state": self.auth_state,
            "probe_state": self.probe_state,
            "readback_state": self.readback_state,
            "official_mcp_verified": self.official_mcp_verified,
            "enabled": self.enabled,
        }


def compute_service_availability(record: dict[str, Any], state: OrthogonalState) -> str:
    """Honesty invariant: unverified, excluded, or channel-only providers NEVER report READY."""
    if record.get("role") in EXCLUDED_ROLES or record.get("provenance") == "excluded":
        return "EXCLUDED"
    if not state.enabled:
        return "DISABLED"
    if (record.get("execution_boundary", "standard_mcp") != "standard_mcp"
            or record.get("provenance") == "unverified_candidate"):
        return "UNVERIFIED"
    if state.probe_state != "PROBED_OK" or state.readback_state != "READBACK_OK":
        return "UNVERIFIED"
    if record.get("provenance") == "official_mcp" and not state.official_mcp_verified:
        return "UNVERIFIED"
    if state.auth_state not in ("AUTHORIZED", "NOT_REQUIRED"):
        return "AUTH_REQUIRED"
    return "READY"


@dataclass
class GrantRecord:
    grant_id: str
    principal: str
    service_id: str
    scopes: frozenset[str]
    risk_tier: str
    reusable: bool
    max_uses: int | None
    use_count: int
    created_at: datetime
    expires_at: datetime
    revoked: bool = False
    revoked_at: datetime | None = None


class GrantManager:
    """MGRS G09 grant lifecycle: create, reuse, revoke, expire, and cross-user isolation."""

    def __init__(self, *, clock: Callable[[], datetime] | None = None):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._grants: dict[str, GrantRecord] = {}

    def create_grant(
        self,
        principal: str,
        service_id: str,
        scopes: list[str] | tuple[str, ...] | set[str] | frozenset[str],
        *,
        ttl_seconds: int = 3600,
        max_uses: int | None = None,
        risk_tier: str = "E1",
        reusable: bool = True,
    ) -> GrantRecord:
        if not isinstance(principal, str) or not principal.strip():
            raise ValueError("principal_required")
        if not isinstance(service_id, str) or not service_id.strip():
            raise ValueError("service_id_required")
        scope_set = frozenset(s for s in scopes if isinstance(s, str) and s.strip())
        if not scope_set:
            raise ValueError("grant_scopes_required")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds_must_be_positive")
        if max_uses is not None and max_uses <= 0:
            raise ValueError("max_uses_must_be_positive")

        now = self._clock()
        gid = f"grt-{uuid.uuid4().hex[:14]}"
        record = GrantRecord(
            grant_id=gid,
            principal=principal.strip(),
            service_id=service_id.strip(),
            scopes=scope_set,
            risk_tier=risk_tier,
            reusable=reusable,
            max_uses=max_uses,
            use_count=0,
            created_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        with self._lock:
            self._grants[gid] = record
        return record

    def get_grant(self, grant_id: str) -> GrantRecord | None:
        with self._lock:
            return self._grants.get(grant_id)

    def revoke_grant(self, grant_id: str, *, principal: str | None = None) -> GrantRecord:
        with self._lock:
            grant = self._grants.get(grant_id)
            if grant is None:
                raise GrantRequiredError(f"unknown_grant:{grant_id}")
            if principal is not None and grant.principal != principal:
                raise GrantIsolationError("cannot_revoke_other_users_grant")
            grant.revoked = True
            grant.revoked_at = self._clock()
            return grant

    def validate_grant(
        self,
        grant_id: str | None,
        *,
        principal: str,
        service_id: str,
        scope: str,
        consume: bool = False,
    ) -> GrantRecord:
        if not grant_id or not isinstance(grant_id, str):
            raise GrantRequiredError(f"mgrs_g09_grant_required_for:{service_id}.{scope}")
        with self._lock:
            grant = self._grants.get(grant_id)
            if grant is None:
                raise GrantRequiredError(f"unknown_grant:{grant_id}")
            if grant.principal != principal:
                raise GrantIsolationError(
                    f"cross_user_grant_denied:owner={grant.principal}:caller={principal}"
                )
            if grant.service_id != service_id:
                raise GrantScopeError(
                    f"grant_service_mismatch:expected={grant.service_id}:got={service_id}"
                )
            if scope not in grant.scopes and "*" not in grant.scopes:
                raise GrantScopeError(f"grant_missing_scope:{scope}")
            if grant.revoked:
                raise GrantRevokedError(f"grant_revoked:{grant_id}")
            now = self._clock()
            if now >= grant.expires_at:
                raise GrantExpiredError(f"grant_expired:{grant_id}")
            if not grant.reusable and grant.use_count >= 1:
                raise GrantExhaustedError(f"single_use_grant_exhausted:{grant_id}")
            if grant.max_uses is not None and grant.use_count >= grant.max_uses:
                raise GrantExhaustedError(f"grant_max_uses_exhausted:{grant_id}")
            if consume:
                grant.use_count += 1
            return grant


@dataclass(frozen=True)
class ExecutionResult:
    status: str  # 'OK' | 'WAIT_AUTH' | 'UNVERIFIED'
    service_id: str
    action: str
    provenance: str
    is_official: bool
    auth_state: str
    probe_state: str
    readback_state: str
    data: dict[str, Any] | None = None
    manual_fallback_url: str | None = None
    reason: str | None = None
    source: str | None = None
    updated_at: str | None = None
    url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "service_id": self.service_id,
            "action": self.action,
            "provenance": self.provenance,
            "is_official": self.is_official,
            "auth_state": self.auth_state,
            "probe_state": self.probe_state,
            "readback_state": self.readback_state,
            "data": self.data,
            "manual_fallback_url": self.manual_fallback_url,
            "reason": self.reason,
            "source": self.source,
            "updated_at": self.updated_at,
            "url": self.url,
        }


class NativeServiceRegistry:
    """Canonical NS01-NS02 registry with orthogonal state and MGRS G09."""

    def __init__(
        self,
        *,
        grant_manager: GrantManager | None = None,
        channel_registry: ChannelRegistry | None = None,
        clock: Callable[[], datetime] | None = None,
        host_authority_adapter: Any | None = None,
        host_ref: str | None = None,
        include_incremental: bool = False,
    ):
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.grants = grant_manager or GrantManager(clock=self._clock)
        self.channels = channel_registry or ChannelRegistry()
        self._lock = threading.RLock()
        self._records: dict[str, dict[str, Any]] = {}
        self._name_index: dict[str, str] = {}
        self._states: dict[str, OrthogonalState] = {}
        self._credentials: dict[tuple[str, str], str] = {}  # (principal, service_id) -> opaque ref
        self._authority_adapter: Any | None = None
        self._authority_host_ref: str | None = None

        # The default preserves the original audit cohort. The capability facade opts into the full catalog.
        records = CANDIDATE_SERVICE_RECORDS
        if include_incremental:
            records += INCREMENTAL_SERVICE_RECORDS
        for raw in records:
            rec = _project_service_record(raw)
            sid = rec["service_id"]
            if sid in self._records:
                raise ValueError(f"duplicate_service_id:{sid}")
            self._records[sid] = rec
            self._name_index[rec["name"]] = sid
            is_excluded = rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded"
            self._states[sid] = OrthogonalState(
                discovery_state="EXCLUDED" if is_excluded else ("CATALOGED" if rec["tier"] in ("A", "B", "C", "D") else "CANDIDATE"),
                auth_state="DENIED" if is_excluded else ("NOT_REQUIRED" if rec["auth_mode"] == "public_unauthenticated" else "UNCONFIGURED"),
                probe_state="UNSUPPORTED" if is_excluded else "NOT_PROBED",
                readback_state="NOT_VERIFIED",
                official_mcp_verified=False,
                enabled=not is_excluded,
            )
        for sid, rec in self._records.items():
            for alias in rec["aliases"]:
                if alias in self._records or alias in self._name_index:
                    raise ValueError(f"duplicate_service_alias:{alias}")
                self._name_index[alias] = sid
        if host_authority_adapter is not None:
            self.bridge_authority_adapter(host_authority_adapter, host_ref=host_ref)
        self._bound_mcp_configs: dict[str, Any] = {}

    @staticmethod
    def _parse_iso_dt(value: str | datetime) -> datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))

    def _resolve_bridged_service_id(self, *candidates: str | None) -> str | None:
        for cand in candidates:
            if not isinstance(cand, str) or not cand.strip():
                continue
            key = cand.strip()
            if key in self._records:
                return key
            if key in self._name_index:
                return self._name_index[key]
        return None

    def _is_adapter_grant_revoked(self, adapter: Any, grant_id: str, grant_obj: Any | None = None) -> bool:
        retired = getattr(adapter, "_retired_grant_ids", set())
        if grant_id in retired:
            return True
        fence = getattr(adapter, "revocation_fence", None)
        if fence is not None and fence.is_grant_revoked(grant_id):
            return True
        if grant_obj is not None:
            if getattr(grant_obj, "revoked", False):
                return True
            pid = getattr(grant_obj, "plugin_id", None)
            if pid and fence is not None and fence.is_plugin_disabled(pid):
                return True
            iid = getattr(grant_obj, "installation_id", None)
            if iid:
                insts = getattr(adapter, "_installations", {})
                inst = insts.get(iid)
                if inst is not None:
                    if not getattr(inst, "enabled", True):
                        return True
                    if getattr(grant_obj, "generation", 0) < getattr(inst, "generation", 0):
                        return True
                if fence is not None and getattr(grant_obj, "generation", 0) < fence.min_allowed_generation(iid):
                    return True
        return False

    def _project_adapter_grant_locked(self, adapter: Any, grant_id: str, grant_obj: Any) -> tuple[str | None, bool]:
        revoked = self._is_adapter_grant_revoked(adapter, grant_id, grant_obj)
        sid = self._resolve_bridged_service_id(
            getattr(grant_obj, "raw_server_id", None),
            getattr(grant_obj, "raw_provider_id", None),
            getattr(grant_obj, "plugin_id", None),
        )
        if sid is None:
            return None, revoked
        rec = self._records[sid]
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            revoked = True

        hi = getattr(grant_obj, "host_identity", None)
        principal = getattr(hi, "principal", "owner") if hi is not None else "owner"
        scopes_raw = set(getattr(grant_obj, "scopes", ()) or ())
        raw_tool = getattr(grant_obj, "raw_tool_name", None)
        if isinstance(raw_tool, str) and raw_tool.strip():
            scopes_raw.add(raw_tool.strip())
        # Bridge generic plugin scope 'tool.invoke' to vertical actions only if explicitly wildcarded
        scope_set = frozenset(s for s in scopes_raw if isinstance(s, str) and s.strip()) or frozenset({"*"})
        issued_dt = self._parse_iso_dt(getattr(grant_obj, "issued_at", self._clock()))
        expires_dt = self._parse_iso_dt(getattr(grant_obj, "expires_at", self._clock() + timedelta(seconds=300)))

        with self.grants._lock:
            existing = self.grants._grants.get(grant_id)
            use_count = existing.use_count if existing is not None else 0
            self.grants._grants[grant_id] = GrantRecord(
                grant_id=grant_id,
                principal=principal,
                service_id=sid,
                scopes=scope_set,
                risk_tier="E1",
                reusable=True,
                max_uses=None,
                use_count=use_count,
                created_at=issued_dt,
                expires_at=expires_dt,
                revoked=revoked,
                revoked_at=self._clock() if revoked else None,
            )
        return sid, revoked

    def _sync_authority_grant_locked(self, grant_id: str | None) -> None:
        adapter = self._authority_adapter
        if adapter is None or not grant_id:
            return
        if self._authority_host_ref is not None and hasattr(adapter, "_resolve_current_host_identity"):
            try:
                adapter._resolve_current_host_identity(self._authority_host_ref)
            except Exception as exc:
                raise GrantRevokedError(f"host_authority_ref_invalid:{exc}") from exc

        grants_map = getattr(adapter, "_grants", {}) or {}
        delegs_map = getattr(adapter, "_delegations", {}) or {}
        grant_obj = grants_map.get(grant_id) or delegs_map.get(grant_id)
        if self._is_adapter_grant_revoked(adapter, grant_id, grant_obj):
            with self.grants._lock:
                existing = self.grants._grants.get(grant_id)
                if existing is not None:
                    existing.revoked = True
                    existing.revoked_at = self._clock()
            raise GrantRevokedError(f"host_authority_grant_revoked:{grant_id}")
        if grant_obj is not None:
            self._project_adapter_grant_locked(adapter, grant_id, grant_obj)

    def bridge_authority_adapter(
        self,
        host_authority_adapter: Any | None,
        *,
        host_ref: str | None = None,
    ) -> dict[str, Any]:
        """Project real grant & revocation state from HostAuthorityAdapter (or keep standalone mode when None)."""
        with self._lock:
            self._authority_adapter = host_authority_adapter
            self._authority_host_ref = host_ref
            if host_authority_adapter is None:
                return {
                    "bridged": False,
                    "mode": "standalone",
                    "projected_active_grants": [],
                    "projected_revoked_grants": [],
                    "retired_grant_ids": [],
                }

            projected_active: list[str] = []
            projected_revoked: list[str] = []
            grants_map = getattr(host_authority_adapter, "_grants", {}) or {}
            for gid, grant_obj in grants_map.items():
                sid, is_revoked = self._project_adapter_grant_locked(host_authority_adapter, gid, grant_obj)
                if sid is not None:
                    if is_revoked:
                        projected_revoked.append(gid)
                    else:
                        projected_active.append(gid)

            # Propagate revocations to any existing grants in GrantManager
            with self.grants._lock:
                for gid, rec in list(self.grants._grants.items()):
                    grant_obj = grants_map.get(gid)
                    if self._is_adapter_grant_revoked(host_authority_adapter, gid, grant_obj):
                        rec.revoked = True
                        rec.revoked_at = self._clock()
                        if gid not in projected_revoked:
                            projected_revoked.append(gid)

            retired = sorted(getattr(host_authority_adapter, "_retired_grant_ids", set()) or ())
            return {
                "bridged": True,
                "mode": "host_authority_adapter",
                "projected_active_grants": sorted(projected_active),
                "projected_revoked_grants": sorted(projected_revoked),
                "retired_grant_ids": retired,
            }

    def resolve_service_id(self, service_id_or_name: str) -> str:
        if service_id_or_name in self._records:
            return service_id_or_name
        if service_id_or_name in self._name_index:
            return self._name_index[service_id_or_name]
        raise ServiceNotFoundError(f"unknown_service:{service_id_or_name}")

    def get_record(self, service_id_or_name: str) -> dict[str, Any]:
        sid = self.resolve_service_id(service_id_or_name)
        rec = dict(self._records[sid])
        for field in ("aliases", "supported_regions", "blocked_regions", "account_eligibility"):
            rec[field] = list(rec[field])
        state = self._states[sid]
        rec["states"] = state.to_dict()
        rec["availability"] = compute_service_availability(rec, state)
        rec["is_official"] = rec["provenance"] in ("official_mcp", "official_sdk")
        rec["channel_only"] = rec["role"] == "channel_only"
        rec["excluded"] = rec["role"] in EXCLUDED_ROLES
        rec["disposition"], rec["reason"] = self._classify_disposition(rec)
        return rec

    def list_records(
        self,
        *,
        tier: str | None = None,
        provenance: str | None = None,
        role: str | None = None,
        include_excluded: bool = True,
    ) -> list[dict[str, Any]]:
        if tier is not None and tier not in TIERS:
            raise ValueError(f"invalid_tier:{tier}")
        if provenance is not None and provenance not in PROVENANCES:
            raise ValueError(f"invalid_provenance:{provenance}")
        out = []
        for sid in self._records:
            rec = self.get_record(sid)
            if not include_excluded and rec["excluded"]:
                continue
            if tier is not None and rec["tier"] != tier:
                continue
            if provenance is not None and rec["provenance"] != provenance:
                continue
            if role is not None and rec["role"] != role:
                continue
            out.append(rec)
        return out

    def summary(self) -> dict[str, Any]:
        by_tier: dict[str, int] = {t: 0 for t in TIERS}
        by_provenance: dict[str, int] = {p: 0 for p in PROVENANCES}
        by_role: dict[str, int] = {}
        for sid in self._records:
            r = self._records[sid]
            by_tier[r["tier"]] = by_tier.get(r["tier"], 0) + 1
            by_provenance[r["provenance"]] = by_provenance.get(r["provenance"], 0) + 1
            by_role[r["role"]] = by_role.get(r["role"], 0) + 1
        return {
            "total_records": len(self._records),
            "by_tier": by_tier,
            "by_provenance": by_provenance,
            "by_role": by_role,
            "channel_count": len(self.channels.list_channels()),
        }

    def is_ready(self, service_id_or_name: str) -> bool:
        rec = self.get_record(service_id_or_name)
        return rec["availability"] == "READY"

    def set_orthogonal_state(
        self,
        service_id_or_name: str,
        *,
        discovery_state: str | None = None,
        auth_state: str | None = None,
        probe_state: str | None = None,
        readback_state: str | None = None,
        official_mcp_verified: bool | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            raise ServiceExcludedError(f"cannot_enable_or_mutate_excluded_service:{sid}")
        with self._lock:
            st = self._states[sid]
            if discovery_state is not None:
                if discovery_state not in DISCOVERY_STATES:
                    raise ValueError(f"invalid_discovery_state:{discovery_state}")
                st.discovery_state = discovery_state
            if auth_state is not None:
                if auth_state not in AUTH_STATES:
                    raise ValueError(f"invalid_auth_state:{auth_state}")
                st.auth_state = auth_state
            if probe_state is not None:
                if probe_state not in PROBE_STATES:
                    raise ValueError(f"invalid_probe_state:{probe_state}")
                st.probe_state = probe_state
            if readback_state is not None:
                if readback_state not in READBACK_STATES:
                    raise ValueError(f"invalid_readback_state:{readback_state}")
                st.readback_state = readback_state
            if official_mcp_verified is not None:
                st.official_mcp_verified = bool(
                    official_mcp_verified and rec["provenance"] == "official_mcp"
                    and rec["execution_boundary"] == "standard_mcp"
                )
            if enabled is not None:
                st.enabled = bool(enabled)
        return self.get_record(sid)

    def set_credential(self, principal: str, service_id_or_name: str, credential_ref: str) -> None:
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]
        if rec["role"] in EXCLUDED_ROLES:
            raise ServiceExcludedError(f"cannot_bind_credential_to_excluded_service:{sid}")
        if not isinstance(credential_ref, str) or not credential_ref.strip():
            raise ValueError("credential_ref_required")
        with self._lock:
            self._credentials[(principal, sid)] = credential_ref.strip()
            self._states[sid].auth_state = "AUTHORIZED"

    def clear_credential(self, principal: str, service_id_or_name: str) -> None:
        sid = self.resolve_service_id(service_id_or_name)
        with self._lock:
            self._credentials.pop((principal, sid), None)
            if self._records[sid]["role"] not in EXCLUDED_ROLES:
                self._states[sid].auth_state = "UNCONFIGURED"

    def create_grant(
        self,
        principal: str,
        service_id_or_name: str,
        scopes: list[str] | tuple[str, ...] | set[str],
        **kwargs: Any,
    ) -> GrantRecord:
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            raise ServiceExcludedError(f"grant_forbidden_for_excluded_service:{sid}")
        return self.grants.create_grant(principal, sid, scopes, **kwargs)

    def discover_tools(self, service_id_or_name: str, *, principal: str | None = None) -> dict[str, Any]:
        """MGRS G09: On-demand tool discovery is allowed WITHOUT an execution grant."""
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            return {
                "service_id": sid,
                "name": rec["name"],
                "excluded": True,
                "role": rec["role"],
                "provenance": rec["provenance"],
                "grant_required_for_execution": True,
                "tools": [],
                "reason": rec["scope_notes"],
            }
        if rec["execution_boundary"] != "standard_mcp":
            return {
                **self.get_record(sid),
                "grant_required_for_execution": True,
                "tools": [],
                "unsupported_actions": [],
            }
        contract = VERTICAL_ACTION_CONTRACTS.get(sid)
        with self._lock:
            st = self._states[sid]
            st.discovery_state = "TOOLS_DISCOVERED"
        tools = []
        if contract:
            for action_name, spec in contract["actions"].items():
                tools.append({
                    "action": action_name,
                    "risk_tier": spec["risk_tier"],
                    "auth_required": spec["auth_required"],
                    "required_params": list(spec["required"]),
                    "optional_params": list(spec["optional"]),
                    **{
                        key: spec[key]
                        for key in ("access_tier", "execution_mode", "commercial_terms_required")
                        if key in spec
                    },
                })
        return {
            "service_id": sid,
            "name": rec["name"],
            "tier": rec["tier"],
            "provenance": rec["provenance"],
            "is_official": rec["provenance"] in ("official_mcp", "official_sdk"),
            "excluded": False,
            "grant_required_for_execution": True,
            "tools": tools,
            "unsupported_actions": list(contract.get("unsupported_actions", ())) if contract else [],
            "states": self._states[sid].to_dict(),
            "availability": compute_service_availability(rec, self._states[sid]),
        }

    def execute_action(
        self,
        service_id_or_name: str,
        action: str,
        params: dict[str, Any] | None = None,
        *,
        principal: str,
        grant_id: str | None = None,
        adapter: Callable[..., dict[str, Any]] | None = None,
    ) -> ExecutionResult:
        """Execute a vertical service action enforcing MGRS G09 grant separation & honest WAIT_AUTH."""
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]

        # Hard exclusion checks (private social automation, financial trading, channel_only)
        if rec["role"] == "channel_only":
            raise ChannelHistoryAccessDenied(f"channel_only_not_executable_as_service:{sid}")
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            raise ServiceExcludedError(f"hard_excluded_service:{sid}:{rec['role']}")
        self._require_standard_execution(rec)

        contract = VERTICAL_ACTION_CONTRACTS.get(sid)
        if contract is None:
            raise UnsupportedServiceActionError(f"no_vertical_contract_registered:{sid}")
        if action in contract.get("unsupported_actions", ()):
            raise UnsupportedServiceActionError(f"explicitly_unsupported_action:{sid}.{action}")
        action_spec = contract["actions"].get(action)
        if action_spec is None:
            raise UnsupportedServiceActionError(f"unknown_action:{sid}.{action}")

        # MGRS G09: execution DENIED without a valid grant bound to (principal, service_id, action)
        with self._lock:
            self._sync_authority_grant_locked(grant_id)
        self.grants.validate_grant(
            grant_id,
            principal=principal,
            service_id=sid,
            scope=action,
            consume=True,
        )

        # Validate request parameters against vertical schema
        call_params = dict(params or {})
        missing = [k for k in action_spec["required"] if k not in call_params or call_params[k] in (None, "")]
        if missing:
            raise InvalidActionParamsError(f"missing_required_params:{sid}.{action}:{','.join(missing)}")

        cred_ref = self._credentials.get((principal, sid))
        needs_auth = bool(action_spec["auth_required"])
        fallback_url = contract.get("manual_fallback_url") or f"mimi://settings/connections/{sid}"

        if needs_auth and not cred_ref:
            with self._lock:
                self._states[sid].auth_state = "WAIT_AUTH"
            return ExecutionResult(
                status="WAIT_AUTH",
                service_id=sid,
                action=action,
                provenance=rec["provenance"],
                is_official=bool(contract["is_official"]),
                auth_state="WAIT_AUTH",
                probe_state=self._states[sid].probe_state,
                readback_state=self._states[sid].readback_state,
                data=None,
                manual_fallback_url=fallback_url,
                reason="live_credentials_absent",
            )

        if adapter is None:
            return ExecutionResult(
                status="UNVERIFIED",
                service_id=sid,
                action=action,
                provenance=rec["provenance"],
                is_official=bool(contract["is_official"]),
                auth_state="AUTHORIZED" if cred_ref else "NOT_REQUIRED",
                probe_state="NOT_PROBED",
                readback_state="NOT_VERIFIED",
                data=None,
                manual_fallback_url=fallback_url,
                reason="live_adapter_not_bound",
            )

        # This call cannot establish an independent readback or authenticate the
        # catalog's claimed MCP provenance. Clear old claims even if it raises.
        with self._lock:
            st = self._states[sid]
            st.discovery_state = "TOOLS_DISCOVERED"
            st.auth_state = "AUTHORIZED" if cred_ref else "NOT_REQUIRED"
            st.probe_state = "PROBE_FAILED"
            st.readback_state = "NOT_VERIFIED"
            st.official_mcp_verified = False

        raw = adapter(
            service_id=sid,
            action=action,
            params=call_params,
            credential_ref=cred_ref,
        )
        # Keep existing payload-shaped callers (including empty search results),
        # but reject malformed, error, WAIT, and metadata-only acknowledgments.
        metadata = {
            "source", "updated_at", "url", "status", "ok", "success",
            "error", "errors", "isError", "usage", "service_id", "action",
            "provenance", "is_official", "probe_state", "readback_state",
            "official_mcp_verified",
        }
        valid = isinstance(raw, dict) and bool(raw)
        if valid:
            valid = (
                all(isinstance(key, str) for key in raw)
                and not raw.get("error") and not raw.get("errors")
                and ("isError" not in raw or raw["isError"] is False)
                and all(key not in raw or raw[key] is True for key in ("ok", "success"))
                and ("status" not in raw or (
                    isinstance(raw["status"], str)
                    and raw["status"].upper() in {"OK", "SUCCESS", "SUCCEEDED", "COMPLETED"}
                ))
                and any(
                    key not in metadata and value is not None
                    and (not isinstance(value, str) or bool(value.strip()))
                    for key, value in raw.items()
                )
            )
        if not valid:
            return ExecutionResult(
                status="UNVERIFIED",
                service_id=sid,
                action=action,
                provenance=rec["provenance"],
                is_official=bool(contract["is_official"]),
                auth_state="AUTHORIZED" if cred_ref else "NOT_REQUIRED",
                probe_state="PROBE_FAILED",
                readback_state="NOT_VERIFIED",
                data=None,
                manual_fallback_url=fallback_url,
                reason="adapter_result_invalid_or_unsuccessful",
            )

        now_iso = self._clock().isoformat()
        with self._lock:
            self._states[sid].probe_state = "PROBED_OK"

        normalized = {
            "service_id": sid,
            "action": action,
            "provenance": rec["provenance"],
            "is_official": bool(contract["is_official"]),
            "source": raw.get("source") or rec["name"],
            "updated_at": raw.get("updated_at") or now_iso,
            "url": raw.get("url") or rec["doc_url"],
            "payload": raw,
        }
        return ExecutionResult(
            status="OK",
            service_id=sid,
            action=action,
            provenance=rec["provenance"],
            is_official=bool(contract["is_official"]),
            auth_state=self._states[sid].auth_state,
            probe_state="PROBED_OK",
            readback_state="NOT_VERIFIED",
            data=normalized,
            source=normalized["source"],
            updated_at=normalized["updated_at"],
            url=normalized["url"],
        )

    @staticmethod
    def _require_standard_execution(rec: dict[str, Any]) -> None:
        boundary = rec["execution_boundary"]
        if boundary != "standard_mcp":
            raise UnsupportedServiceActionError(f"execution_boundary:{rec['service_id']}:{boundary}")

    def bind_mcp_server(self, service_id_or_name: str, mcp_config: Any) -> dict[str, Any]:
        """Bind a standard MCP server config without vertical boilerplate."""
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]
        if rec["role"] == "channel_only":
            raise ChannelHistoryAccessDenied(f"channel_only_not_bindable_as_mcp:{sid}")
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            raise ServiceExcludedError(f"hard_excluded_service:{sid}:{rec['role']}")
        self._require_standard_execution(rec)
        with self._lock:
            self._bound_mcp_configs[sid] = mcp_config
        return {
            "service_id": sid,
            "provenance": rec["provenance"],
            "transport": getattr(mcp_config, "transport", None),
            "bound": True,
        }

    def verify_independent_readback(
        self,
        service_id_or_name: str,
        *,
        action: str,
        adapter_result: Any,
        verifier: Callable[[str, str, Any], Any],
        principal: str = "host",
    ) -> dict[str, Any]:
        """Run an independent post-call state readback oracle; never trusts adapter self-reports alone."""
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]
        if rec["role"] == "channel_only":
            raise ChannelHistoryAccessDenied(f"channel_only_not_executable_as_service:{sid}")
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            raise ServiceExcludedError(f"hard_excluded_service:{sid}:{rec['role']}")

        self._require_standard_execution(rec)
        raw_verdict = verifier(sid, action, adapter_result)
        if isinstance(raw_verdict, bool):
            verified = raw_verdict
            oracle_name = getattr(verifier, "__name__", "independent_verifier")
            detail: dict[str, Any] = {}
        elif hasattr(raw_verdict, "verified") and hasattr(raw_verdict, "state"):
            verified = bool(raw_verdict.verified and raw_verdict.state == "READBACK_OK")
            oracle_name = str(getattr(raw_verdict, "oracle", "independent_verifier"))
            detail = dict(getattr(raw_verdict, "detail", {}) or {})
        elif isinstance(raw_verdict, dict):
            verified = bool(raw_verdict.get("verified") is True)
            oracle_name = str(raw_verdict.get("oracle") or "independent_verifier")
            detail = dict(raw_verdict.get("detail") or {})
        else:
            verified = False
            oracle_name = "invalid_verifier_return"
            detail = {}

        with self._lock:
            st = self._states[sid]
            if verified and st.probe_state == "PROBED_OK":
                st.readback_state = "READBACK_OK"
                if rec["provenance"] == "official_mcp":
                    st.official_mcp_verified = True
            else:
                st.readback_state = "READBACK_FAILED" if not verified else "NOT_VERIFIED"
                st.official_mcp_verified = False
            snapshot = {
                "service_id": sid,
                "action": action,
                "principal": principal,
                "verified": bool(verified and st.readback_state == "READBACK_OK"),
                "probe_state": st.probe_state,
                "readback_state": st.readback_state,
                "official_mcp_verified": st.official_mcp_verified,
                "oracle": oracle_name,
                "detail": detail,
            }
        return snapshot

    def execute_bound_mcp_tool(
        self,
        service_id_or_name: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        principal: str = "host",
        grant_id: str | None = None,
        invocation_context: Any | None = None,
        independent_readback: Callable[[dict[str, Any], dict[str, Any]], Any] | None = None,
        manager: Any | None = None,
        timeout_s: float = 10.0,
    ) -> ExecutionResult:
        """Execute a standard MCP tool call through CanonicalMcpManager with MGRS G09 & readback honesty."""
        sid = self.resolve_service_id(service_id_or_name)
        rec = self._records[sid]
        if rec["role"] == "channel_only":
            raise ChannelHistoryAccessDenied(f"channel_only_not_executable_as_service:{sid}")
        if rec["role"] in EXCLUDED_ROLES or rec["provenance"] == "excluded":
            raise ServiceExcludedError(f"hard_excluded_service:{sid}:{rec['role']}")
        self._require_standard_execution(rec)

        # MGRS G09 grant check bound to (principal, service_id, tool_name)
        with self._lock:
            self._sync_authority_grant_locked(grant_id)
        self.grants.validate_grant(
            grant_id,
            principal=principal,
            service_id=sid,
            scope=tool_name,
            consume=True,
        )

        cred_ref = self._credentials.get((principal, sid))
        needs_auth = rec["auth_mode"] != "public_unauthenticated"
        fallback_url = f"mimi://settings/connections/{sid}"
        if needs_auth and not cred_ref:
            with self._lock:
                self._states[sid].auth_state = "WAIT_AUTH"
            return ExecutionResult(
                status="WAIT_AUTH",
                service_id=sid,
                action=tool_name,
                provenance=rec["provenance"],
                is_official=rec["provenance"] in ("official_mcp", "official_sdk"),
                auth_state="WAIT_AUTH",
                probe_state=self._states[sid].probe_state,
                readback_state="NOT_VERIFIED",
                data=None,
                manual_fallback_url=fallback_url,
                reason="live_credentials_absent",
            )

        with self._lock:
            mcp_config = self._bound_mcp_configs.get(sid)
        if mcp_config is None:
            return ExecutionResult(
                status="UNVERIFIED",
                service_id=sid,
                action=tool_name,
                provenance=rec["provenance"],
                is_official=rec["provenance"] in ("official_mcp", "official_sdk"),
                auth_state="AUTHORIZED" if cred_ref else "NOT_REQUIRED",
                probe_state="NOT_PROBED",
                readback_state="NOT_VERIFIED",
                data=None,
                manual_fallback_url=fallback_url,
                reason="live_mcp_server_not_bound",
            )

        from adapters.plugin_gateway.mcp.parallel_audit import (
            BoundedMcpServerTarget,
            BoundedParallelMcpAuditor,
        )

        target = BoundedMcpServerTarget(
            service_id=sid,
            config=mcp_config,
            provenance=rec["provenance"],
            auth_mode=rec["auth_mode"],
            requires_auth=needs_auth,
            auth_present=bool(cred_ref),
            is_local_demo=False,
            probe_tool_name=tool_name,
            probe_tool_arguments=dict(arguments or {}),
            invocation_context=invocation_context,
            independent_readback=independent_readback,
            timeout_s=timeout_s,
        )
        auditor = BoundedParallelMcpAuditor(
            max_concurrency=1,
            manager_factory=(lambda: manager) if manager is not None else None,
            dispose_manager=(manager is None),
        )
        probe = auditor.audit_target(target)
        with self._lock:
            st = self._states[sid]
            st.discovery_state = "TOOLS_DISCOVERED" if probe["tools"] else st.discovery_state
            st.auth_state = probe["auth_state"]
            st.probe_state = probe["probe_state"]
            st.readback_state = probe["readback_state"]
            st.official_mcp_verified = bool(
                probe["official_mcp_verified"] and rec["provenance"] == "official_mcp"
            )

        if probe["audit_state"] == "WAIT_AUTH":
            res_status = "WAIT_AUTH"
        elif probe["call_executed"] and probe["call_substantive"]:
            res_status = "OK"
        else:
            res_status = "UNVERIFIED"

        return ExecutionResult(
            status=res_status,
            service_id=sid,
            action=tool_name,
            provenance=rec["provenance"],
            is_official=rec["provenance"] in ("official_mcp", "official_sdk"),
            auth_state=probe["auth_state"],
            probe_state=probe["probe_state"],
            readback_state=probe["readback_state"],
            data=probe if res_status == "OK" else None,
            source=rec["name"],
            updated_at=self._clock().isoformat(),
            url=rec.get("doc_url"),
            manual_fallback_url=fallback_url if res_status != "OK" else None,
            reason=None if res_status == "OK" else probe["reason"],
        )

    @staticmethod
    def _default_candidates_md_path() -> Path:
        return (
            Path(__file__).resolve().parents[2]
            / "docs"
            / "plans"
            / "2026-11-28-v18-ios-testflight-motion"
            / "NATIVE_SERVICE_CANDIDATES.md"
        )

    @staticmethod
    def _parse_candidates_markdown(md_path: Path) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        section = ""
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
            cols = [c.strip() for c in line.strip("|").split("|")]
            if not cols:
                continue
            raw_name = cols[0]
            m = re.match(r"^\[([^\]]+)\]\(([^)]+)\)$", raw_name)
            name = m.group(1).strip() if m else raw_name
            doc_url = m.group(2).strip() if m else ""
            rows.append({"name": name, "section": section, "doc_url": doc_url})
        return rows

    def _classify_disposition(self, rec: dict[str, Any]) -> tuple[str, str]:
        role = rec.get("role")
        sid = rec.get("service_id", "")
        if role == "channel_only":
            return "CHANNEL_ONLY", "interactive_channel_only_no_service_execution"
        if role in EXCLUDED_ROLES or rec.get("provenance") == "excluded":
            return "HARD_EXCLUDED", f"hard_excluded:{role}"
        if rec["execution_boundary"] == _DELIVERY_BOUNDARY:
            return "INVESTIGATION_PENDING", "food_delivery_integration_under_investigation"
        if rec["execution_boundary"] == _PAYMENT_BOUNDARY:
            return "INVESTIGATION_PENDING", "isolated_payment_gateway_integration_required"
        if rec.get("tier") == "E":
            return "INVESTIGATION_PENDING", "tier_e_investigation_or_partnership_pending"
        contract = VERTICAL_ACTION_CONTRACTS.get(sid)
        if rec.get("auth_mode") == "public_unauthenticated" or (
            contract is not None and contract.get("auth_required") is False
        ):
            return "APPLICABLE_LOCAL_OR_ANONYMOUS", "anonymous_or_local_unauthenticated_actions_supported"
        return "APPLICABLE_WAIT_AUTH", f"requires_live_auth:{rec.get('auth_mode', 'manual')}"

    @staticmethod
    def _resolve_repo_head(repo_root: str | Path | None = None) -> str:
        root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
        try:
            proc = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
        return "unknown"

    def _build_disposition_entry(
        self,
        rec: dict[str, Any],
        *,
        section: str,
        md_doc_url: str = "",
    ) -> dict[str, Any]:
        """Build a full provenance/entry/scope disposition entry for one candidate."""
        disp, reason = self._classify_disposition(rec)
        doc_url = rec.get("doc_url") or md_doc_url or None
        scope_notes = rec.get("scope_notes") or ""
        return {
            **rec,
            "is_official": rec["provenance"] in ("official_mcp", "official_sdk"),
            "auth_spec": rec.get("auth_spec") or "",
            "category": rec.get("category") or "",
            "preset": rec.get("preset") or "",
            "doc_url": doc_url,
            # The legacy entry field also carries attributed community endpoints.
            "official_entry": None if rec["provenance"] == "unverified_candidate" else doc_url,
            "scope": scope_notes,
            "scope_notes": scope_notes,
            "disposition": disp,
            "reason": reason,
            "section": section,
        }

    def export_277_service_disposition(
        self,
        *,
        candidates_md_path: str | Path | None = None,
        repo_root: str | Path | None = None,
    ) -> dict[str, Any]:
        """Map every one of the 277 candidate services into a concrete disposition with zero omissions."""
        md_path = Path(candidates_md_path) if candidates_md_path is not None else self._default_candidates_md_path()
        md_rows: list[dict[str, str]] = []
        if md_path.is_file():
            md_rows = self._parse_candidates_markdown(md_path)

        records_out: list[dict[str, Any]] = []
        counts: dict[str, int] = {cat: 0 for cat in DISPOSITION_CATEGORIES}
        provenance_counts: dict[str, int] = {prov: 0 for prov in PROVENANCES}
        by_disposition: dict[str, list[dict[str, Any]]] = {cat: [] for cat in DISPOSITION_CATEGORIES}
        seen_names: set[str] = set()
        omitted: list[str] = []

        if md_rows:
            for row in md_rows:
                name = row["name"]
                seen_names.add(name)
                sid = self._name_index.get(name)
                if sid is None or name != self._records[sid]["name"]:
                    omitted.append(name)
                    continue
                if self._records[sid]["record_origin"] == INCREMENTAL_RECORD_ORIGIN:
                    omitted.append(name)
                    continue
                entry = self._build_disposition_entry(
                    self._records[sid],
                    section=row["section"],
                    md_doc_url=row.get("doc_url", ""),
                )
                records_out.append(entry)
                counts[entry["disposition"]] += 1
                provenance_counts[entry["provenance"]] = provenance_counts.get(entry["provenance"], 0) + 1
                by_disposition[entry["disposition"]].append(entry)
            for rec in CANDIDATE_SERVICE_RECORDS:
                if rec["name"] not in seen_names:
                    omitted.append(rec["name"])
        else:
            for rec in CANDIDATE_SERVICE_RECORDS:
                entry = self._build_disposition_entry(self._records[rec["service_id"]], section=rec["tier"])
                records_out.append(entry)
                counts[entry["disposition"]] += 1
                provenance_counts[entry["provenance"]] = provenance_counts.get(entry["provenance"], 0) + 1
                by_disposition[entry["disposition"]].append(entry)

        repo_head = self._resolve_repo_head(repo_root)
        return {
            "candidate_sha": repo_head,
            "repo_head": repo_head,
            "generated_at_utc": self._clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
            "total": len(records_out),
            "expected_total": len(CANDIDATE_SERVICE_RECORDS),
            "source": str(md_path) if md_rows else "CANDIDATE_SERVICE_RECORDS",
            "md_parsed_count": len(md_rows) if md_rows else len(CANDIDATE_SERVICE_RECORDS),
            "omitted_candidates": omitted,
            "counts": counts,
            "provenance_counts": provenance_counts,
            "by_disposition": by_disposition,
            "records": records_out,
        }

    @staticmethod
    def _run_local_probe(
        argv: list[str],
        *,
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> dict[str, Any]:
        run_fn = runner or (
            lambda cmd, **kw: subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=kw.get("timeout", 5.0),
                check=False,
            )
        )
        try:
            proc = run_fn(argv, timeout=5.0)
            return {
                "installed": True,
                "returncode": int(proc.returncode),
                "stdout": (proc.stdout or "").strip(),
                "stderr": (proc.stderr or "").strip(),
            }
        except FileNotFoundError:
            return {"installed": False, "returncode": 127, "stdout": "", "stderr": "not_found"}
        except (subprocess.TimeoutExpired, OSError) as exc:
            return {"installed": False, "returncode": -1, "stdout": "", "stderr": str(exc)}

    @staticmethod
    def _probe_http_entry(url: str | None, *, timeout: float = 6.0) -> dict[str, Any]:
        """Read-only HTTP reachability & SHA-256 readback for an official service entry URL."""
        if not url or not str(url).startswith(("http://", "https://")):
            return {"checked": False, "reachable": False, "http_status": None, "reason": "no_http_entry_url"}
        req = urllib.request.Request(
            str(url),
            method="GET",
            headers={"User-Agent": "MimiV18ServiceRegistryProbe/1.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read(65536)
                return {
                    "checked": True,
                    "reachable": 200 <= int(resp.status) < 400,
                    "http_status": int(resp.status),
                    "final_url": str(resp.geturl()),
                    "bytes_read": len(body),
                    "content_sha256": hashlib.sha256(body).hexdigest(),
                }
        except urllib.error.HTTPError as exc:
            return {
                "checked": True,
                "reachable": False,
                "http_status": int(exc.code),
                "final_url": str(url),
                "error": f"http_error_{exc.code}",
            }
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            return {
                "checked": True,
                "reachable": False,
                "http_status": None,
                "final_url": str(url),
                "error": str(exc)[:180],
            }

    def _probe_anonymous_service_contract(
        self,
        sid: str,
        rec: dict[str, Any],
        *,
        principal: str,
        check_remote_entries: bool,
    ) -> dict[str, Any]:
        """Invoke real tool discovery, G09 enforcement, and honest adapter/entry readback for an anonymous service."""
        discovered = self.discover_tools(sid, principal=principal)
        tools = discovered.get("tools") or []
        anon_action = next((t["action"] for t in tools if not t.get("auth_required")), None)

        g09_enforced = False
        probe_params: dict[str, Any] = {}
        if anon_action:
            spec = VERTICAL_ACTION_CONTRACTS[sid]["actions"][anon_action]
            probe_params = {k: "probe" for k in spec.get("required", ())}
            try:
                self.execute_action(sid, anon_action, probe_params, principal=principal, grant_id=None)
            except GrantRequiredError:
                g09_enforced = True

        adapter_status = "NOT_INVOKED"
        adapter_reason = "no_unauthenticated_action"
        if anon_action:
            temp_grant = self.create_grant(
                principal,
                sid,
                [anon_action],
                ttl_seconds=60,
                max_uses=1,
                reusable=False,
            )
            exec_res = self.execute_action(
                sid,
                anon_action,
                probe_params,
                principal=principal,
                grant_id=temp_grant.grant_id,
                adapter=None,
            )
            adapter_status = exec_res.status
            adapter_reason = exec_res.reason or ""

        entry_probe = (
            self._probe_http_entry(rec.get("doc_url"))
            if check_remote_entries
            else {"checked": False, "reachable": None, "reason": "remote_entry_check_disabled"}
        )
        discovery_ok = bool(tools) and self._states[sid].discovery_state == "TOOLS_DISCOVERED"
        readback_ok = discovery_ok and g09_enforced and (
            not check_remote_entries or bool(entry_probe.get("reachable"))
        )
        return {
            "service_id": sid,
            "disposition": "APPLICABLE_LOCAL_OR_ANONYMOUS",
            "provenance": rec["provenance"],
            "is_official": rec["provenance"] in ("official_mcp", "official_sdk"),
            "official_entry": rec.get("doc_url"),
            "scope": rec.get("scope_notes") or "",
            "auth_state": "NOT_REQUIRED",
            "status": "ANONYMOUS_READY_FOR_DISCOVERY",
            "requires_login": False,
            "discovery_verified": discovery_ok,
            "discovered_actions": [t["action"] for t in tools],
            "unsupported_actions": list(discovered.get("unsupported_actions") or []),
            "g09_grant_enforced": g09_enforced,
            "anonymous_action_tested": anon_action,
            "live_adapter_bound": False,
            "unauthenticated_invocation_status": adapter_status,
            "unauthenticated_invocation_reason": adapter_reason,
            "official_entry_probe": entry_probe,
            "readback_state": "READBACK_OK" if readback_ok else "NOT_VERIFIED",
        }

    def probe_local_or_anonymous_services(
        self,
        *,
        principal: str = "host",
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        include_saas_wait_auth: bool = True,
        repo_root: str | Path | None = None,
        check_remote_entries: bool = False,
    ) -> dict[str, Any]:
        """Safely probe read-only host tools & anonymous services while marking unauthenticated SaaS WAIT_AUTH."""
        resolved_root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
        git_ver = self._run_local_probe(["git", "--version"], runner=runner)
        git_ok = bool(git_ver["installed"] and git_ver["returncode"] == 0)
        git_head = self._run_local_probe(["git", "-C", str(resolved_root), "rev-parse", "HEAD"], runner=runner) if git_ok else {"returncode": 1, "stdout": ""}
        git_log_head = self._run_local_probe(["git", "-C", str(resolved_root), "log", "-1", "--format=%H"], runner=runner) if git_ok else {"returncode": 1, "stdout": ""}
        head_sha = git_head["stdout"] if git_head.get("returncode") == 0 else ""
        log_sha = git_log_head["stdout"] if git_log_head.get("returncode") == 0 else ""
        git_readback_ok = bool(head_sha and log_sha and head_sha == log_sha and len(head_sha) == 40)

        gh_ver = self._run_local_probe(["gh", "--version"], runner=runner)
        gh_auth = (
            self._run_local_probe(["gh", "auth", "status"], runner=runner)
            if gh_ver["installed"] and gh_ver["returncode"] == 0
            else {"installed": gh_ver["installed"], "returncode": 1, "stdout": "", "stderr": "gh_not_authenticated"}
        )
        gh_authed = bool(gh_auth["installed"] and gh_auth["returncode"] == 0)
        gh_login = None
        if gh_authed and runner is None:
            gh_user = self._run_local_probe(["gh", "api", "user", "--jq", ".login"])
            if gh_user.get("returncode") == 0 and gh_user.get("stdout"):
                gh_login = gh_user["stdout"]

        local_tools = {
            "git": {
                "command": "git --version && git rev-parse HEAD",
                "status": "OK" if git_ok else "UNAVAILABLE",
                "auth_state": "NOT_REQUIRED",
                "probe_state": "PROBED_OK" if git_ok else "PROBE_FAILED",
                "readback_state": "READBACK_OK" if git_readback_ok else ("NOT_VERIFIED" if not head_sha else "READBACK_FAILED"),
                "readback_matched": git_readback_ok,
                "repo_head": head_sha or None,
                "output": git_ver["stdout"],
            },
            "gh": {
                "command": "gh --version && gh auth status",
                "installed": bool(gh_ver["installed"] and gh_ver["returncode"] == 0),
                "authenticated": gh_authed,
                "status": "OK" if gh_authed else "WAIT_AUTH",
                "auth_state": "AUTHORIZED" if gh_authed else "WAIT_AUTH",
                "probe_state": "PROBED_OK" if gh_ver["installed"] and gh_ver["returncode"] == 0 else "PROBE_FAILED",
                "readback_state": "READBACK_OK" if gh_login else ("WAIT_AUTH" if not gh_authed else "NOT_VERIFIED"),
                "account_login": gh_login,
                "output": gh_ver["stdout"],
                "fabricated_token": False,
            },
        }

        anonymous_services: list[str] = []
        wait_auth_services: list[str] = []
        service_results: dict[str, dict[str, Any]] = {}

        with self._lock:
            for sid, rec in self._records.items():
                disp, _ = self._classify_disposition(rec)
                if disp == "APPLICABLE_LOCAL_OR_ANONYMOUS":
                    anonymous_services.append(sid)
                    service_results[sid] = self._probe_anonymous_service_contract(
                        sid,
                        rec,
                        principal=principal,
                        check_remote_entries=check_remote_entries,
                    )
                elif include_saas_wait_auth and disp == "APPLICABLE_WAIT_AUTH":
                    has_cred = (principal, sid) in self._credentials
                    if not has_cred:
                        if self._states[sid].auth_state in ("UNCONFIGURED", "WAIT_AUTH"):
                            self._states[sid].auth_state = "WAIT_AUTH"
                        wait_auth_services.append(sid)
                        service_results[sid] = {
                            "service_id": sid,
                            "disposition": disp,
                            "auth_state": "WAIT_AUTH",
                            "status": "WAIT_AUTH",
                            "credential_present": False,
                            "fabricated_token": False,
                        }
                    else:
                        service_results[sid] = {
                            "service_id": sid,
                            "disposition": disp,
                            "auth_state": "AUTHORIZED",
                            "status": "AUTHORIZED",
                            "credential_present": True,
                            "fabricated_token": False,
                        }

        repo_head = head_sha or self._resolve_repo_head(resolved_root)
        return {
            "candidate_sha": repo_head,
            "repo_head": repo_head,
            "principal": principal,
            "local_tools": local_tools,
            "anonymous_services": sorted(anonymous_services),
            "wait_auth_services": sorted(wait_auth_services),
            "results": service_results,
            "fabricated_tokens": 0,
        }


CANDIDATE_SERVICE_RECORDS = (
    {'service_id': 'alibaba_1688', 'name': '1688', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '购物', 'preset': 'cn', 'auth_mode': 'public_unauthenticated', 'auth_spec': '搜索等无需买家身份，支付时绑定；依 host 要求', 'scope_notes': '官方关联开源购物实现，采用 UTP MCP/CLI；Apache 2.0。搜索、购物车、订单；实际商业体由用户选择，支付身份绑定。上游 UTP 运行时及 host 条款另核。', 'doc_url': 'https://github.com/next-1688/1688-utp-shopping'},
    {'service_id': 'asana', 'name': 'Asana', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 及工作区管理员权限', 'scope_notes': 'V2 MCP；注册 MCP OAuth 应用，工作区可阻止应用。', 'doc_url': 'https://developers.asana.com/docs/using-asanas-mcp-server'},
    {'service_id': 'atlassian_rovo', 'name': 'Atlassian Rovo', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 2.1或API Token', 'scope_notes': 'Jira、Confluence等', 'doc_url': 'https://github.com/atlassian/atlassian-mcp-server'},
    {'service_id': 'calendly', 'name': 'Calendly', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '日程', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 2.1 + PKCE + DCR', 'scope_notes': '支持任何符合其 MCP/OAuth 要求的客户端，动态注册，无静态凭证方式。', 'doc_url': 'https://developer.calendly.com/docs/mcp/calendly-mcp-server'},
    {'service_id': 'clickup', 'name': 'ClickUp', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 2.1 + PKCE；不接受个人 API Token', 'scope_notes': '自建客户端明确支持；按工作区及客户端限流。', 'doc_url': 'https://developer.clickup.com/docs/connect-an-ai-assistant-to-clickups-mcp-server'},
    {'service_id': 'github', 'name': 'GitHub', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '开发', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth App或PAT', 'scope_notes': '仓库、代码、Issue、PR、Actions', 'doc_url': 'https://github.com/github/github-mcp-server'},
    {'service_id': 'gmail', 'name': 'Gmail', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'calendar', 'name': 'Google Calendar', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'google_chat', 'name': 'Google Chat', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'google_docs', 'name': 'Google Docs', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'google_drive', 'name': 'Google Drive', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'google_maps', 'name': 'Google Maps', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '地图', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'Key或OAuth', 'scope_notes': '地点、路线、天气、空气质量', 'doc_url': 'https://developers.google.com/maps/ai/maps-experience-agent-tools'},
    {'service_id': 'google_people', 'name': 'Google People API', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'google_sheets', 'name': 'Google Sheets', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'google_slides', 'name': 'Google Slides', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'google_tasks', 'name': 'Google Tasks', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公与个人事务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth；应用验证和组织权限视范围而定', 'scope_notes': 'Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers'},
    {'service_id': 'home_assistant', 'name': 'Home Assistant', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '智能家居', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': '用户自部署及OAuth', 'scope_notes': '用户暴露设备和状态、可选管理工具', 'doc_url': 'https://www.home-assistant.io/integrations/mcp_server'},
    {'service_id': 'notion', 'name': 'Notion', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '待核', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '用户/工作区授权', 'scope_notes': '官方明确支持任意 MCP 客户端连接；组织可限制批准客户端。', 'doc_url': 'https://www.notion.com/help/notion-mcp'},
    {'service_id': 'shopify_shop', 'name': 'Shopify Shop', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '购物', 'preset': 'global', 'auth_mode': 'public_unauthenticated', 'auth_spec': '公开搜索免鉴权，涉及买家账号按官方授权', 'scope_notes': '官方支持应用后端及 MCP 客户端；商品搜索无需账号及 API Key，购物/账号权限区分。', 'doc_url': 'https://shopify.dev/docs/agents/shop-mcp'},
    {'service_id': 'todoist', 'name': 'Todoist', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth', 'scope_notes': '官方远程 MCP 与可复用工具库，管理个人任务。', 'doc_url': 'https://github.com/doist/todoist-mcp'},
    {'service_id': 'trello', 'name': 'Trello', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 2.0', 'scope_notes': '任意兼容 MCP 客户端；单工作区连接，读写搜索授权。', 'doc_url': 'https://github.com/atlassian/trello-mcp-server'},
    {'service_id': 'wps', 'name': 'WPS', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '企业试用申请', 'scope_notes': 'WPS 365企业API；不能推及消费版所有能力', 'doc_url': 'https://open.wps.cn/documents/app-integration-dev/mcp-server/introduction'},
    {'service_id': 'zoom', 'name': 'Zoom', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '待核', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 2.1 PKCE；需要相应开发/管理权限', 'scope_notes': '支持自建外部 MCP client；会议、聊天等按产品开放。', 'doc_url': 'https://developers.zoom.us/docs/mcp/servers/'},
    {'service_id': 'qichacha', 'name': '企查查', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '企业信息', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'API Key', 'scope_notes': '工商、法律、招投标、文档', 'doc_url': 'https://agent.qcc.com/guide'},
    {'service_id': 'bocha_search', 'name': '博查搜索', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '搜索', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'API Key', 'scope_notes': '全网搜索', 'doc_url': 'https://github.com/BochaAI/bocha-search-mcp'},
    {'service_id': 'tongcheng_tmc', 'name': '同程商旅', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '出行', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '企业客户或合作伙伴', 'scope_notes': '企业差旅资源及规则', 'doc_url': 'https://tmc.ly.com/zh/resources/updates/open-mcp-skills-cli'},
    {'service_id': 'caiyun_weather', 'name': '彩云天气', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '天气', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '开发者 API Key', 'scope_notes': '实时天气、小时及周预报、历史天气与预警；官方远程 HTTP 和本地 STDIO。', 'doc_url': 'https://docs.caiyunapp.com/weather-api/mcp.html'},
    {'service_id': 'didi', 'name': '滴滴', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '出行', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'MCP Key，按等级开通', 'scope_notes': 'Beta跳转；Pro呼叫、取消、联系司机；Pro+企业定制', 'doc_url': 'https://mcp.didichuxing.com/'},
    {'service_id': 'baidu_maps', 'name': '百度地图', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '地图', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'AK及接口权限', 'scope_notes': '位置、路线、天气', 'doc_url': 'https://github.com/baidu-maps/mcp'},
    {'service_id': 'baidu_netdisk', 'name': '百度网盘', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '文件', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '用户 Access Token', 'scope_notes': '官方支持 SSE 和本地 Python STDIO；上传工具仅本地接入。', 'doc_url': 'https://github.com/baidu-netdisk/mcp'},
    {'service_id': 'zhihu', 'name': '知乎', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '社区搜索', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'Access Secret / Bearer', 'scope_notes': '官方统一 MCP：站内搜索、全网搜索、热榜、直答；工具权限、配额分别核定。', 'doc_url': 'https://developer.zhihu.com/docs?key=unified_mcp'},
    {'service_id': 'tencent_lexiang', 'name': '腾讯乐享', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 或 Access Token；组织权限', 'scope_notes': '官方知识库 MCP，检索、阅读、创建编辑、结构管理、文件及会议录制导入。', 'doc_url': 'https://github.com/tencent-lexiang/lexiang-mcp-server'},
    {'service_id': 'tencent_meeting', 'name': '腾讯会议', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'Token及账号权限', 'scope_notes': '预约、日程、录制、纪要', 'doc_url': 'https://cloud.tencent.com/document/product/1095/133826'},
    {'service_id': 'tencent_maps', 'name': '腾讯地图', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '地图', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'Key及配额', 'scope_notes': '地点、路线、交通、天气', 'doc_url': 'https://lbs.qq.com/service/MCPServer/MCPServerGuide/overview'},
    {'service_id': 'tencent_docs', 'name': '腾讯文档', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': 'QQ/微信账号授权', 'scope_notes': '授权文档操作', 'doc_url': 'https://docs.qq.com/open/document/mcp/'},
    {'service_id': 'yuque', 'name': '语雀', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '知识管理', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人Token/会员资格待核', 'scope_notes': '授权知识库操作', 'doc_url': 'https://github.com/yuque/yuque-mcp-server'},
    {'service_id': 'tuniu', 'name': '途牛', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '出行', 'preset': 'cn', 'auth_mode': 'oauth', 'auth_spec': 'OAuth 2.1；CLI 可用开发者 API Key', 'scope_notes': '明确面向 AI Agent；支持 DCR、CIMD、预注册。远程 MCP 涵盖订单、酒店、国内机票、火车票、门票；CLI 另有其他旅行产品能力。', 'doc_url': 'https://open.tuniu.com/mcp/docs/guide/mcp-auth.html'},
    {'service_id': 'aliyun_pds', 'name': '阿里云 PDS', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '网盘', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': 'PDS服务授权', 'scope_notes': '企业云盘文件和知识库；非普通阿里云盘', 'doc_url': 'https://help.aliyun.com/zh/pds/drive-and-photo-service-ent/getting-started/connect-and-use-pds-mcp-services'},
    {'service_id': 'feishu', 'name': '飞书/Lark', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'oauth', 'auth_spec': 'App ID/Secret；用户 OAuth；按需最小 scope', 'scope_notes': '官方 MCP，Beta；应用及用户身份按 scope 调用。README 明示文件上传下载、直接编辑云文档暂不支持。飞书和 Lark 应用凭证独立。', 'doc_url': 'https://github.com/larksuite/lark-openapi-mcp'},
    {'service_id': 'variflight', 'name': '飞常准', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '出行', 'preset': 'cn', 'auth_mode': 'oauth', 'auth_spec': 'API Key或OAuth', 'scope_notes': '航班动态、价格、铁路时刻与余票', 'doc_url': 'https://ai.variflight.com/zh'},
    {'service_id': 'amap', 'name': '高德地图', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '地图', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '开发者 Key，商业许可按实际使用场景', 'scope_notes': '本轮重核平台条款：商业许可及封装限制。此前官方 MCP 文档为历史证据，不能推断商业 API 聚合转售已获许可。', 'doc_url': 'https://developer.amap.com/pages/terms/'},
    {'service_id': 'mcdonalds_cn', 'name': '麦当劳中国', 'tier': 'A', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '餐饮', 'preset': 'cn', 'auth_mode': 'browser_handoff', 'auth_spec': '个人扫码激活Token', 'scope_notes': '到店、外送、订单、优惠、营养', 'doc_url': 'https://open.mcd.cn/mcp'},
    {'service_id': 'booking_com', 'name': 'Booking.com', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '出行', 'preset': 'global', 'auth_mode': 'api_key', 'auth_spec': 'Affiliate ID + Demand API Key', 'scope_notes': '官方 MCP 面向 Demand API 合作伙伴，明确需要 partner onboarding。', 'doc_url': 'https://developers.booking.com/mcp-server/docs/get-started'},
    {'service_id': 'dropbox', 'name': 'Dropbox', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '待核', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth', 'scope_notes': '官方公开 beta；DCR 信任客户端列表，独立客户端支持需要核实/申请。', 'doc_url': 'https://help.dropbox.com/integrations/connect-dropbox-mcp-server'},
    {'service_id': 'figma', 'name': 'Figma', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '设计', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'Figma OAuth；客户端准入', 'scope_notes': '官方 MCP 仅允许目录内客户端；新客户端需候补申请。REST API 另行评估，不能等同 MCP 能力。', 'doc_url': 'https://developers.figma.com/docs/figma-mcp-server/remote-server-installation/'},
    {'service_id': 'flomo', 'name': 'flomo', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '知识管理', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '会员/授权待核', 'scope_notes': '笔记检索等，具体工具待核', 'doc_url': 'https://help.flomoapp.com/advance/mcp'},
    {'service_id': 'google_classroom', 'name': 'Google Classroom', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '待核', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth及预览资格', 'scope_notes': '官方 MCP Developer Preview', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers/'},
    {'service_id': 'google_workspace_universal_search', 'name': 'Google Workspace Universal Search', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '待核', 'preset': 'global', 'auth_mode': 'oauth', 'auth_spec': 'OAuth及预览资格', 'scope_notes': '官方 MCP Developer Preview', 'doc_url': 'https://developers.google.com/workspace/guides/configure-mcp-servers/'},
    {'service_id': 'microsoft_work_iq', 'name': 'Microsoft Work IQ', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': 'Entra ID及管理员权限', 'scope_notes': 'Teams、Outlook、Word、OneDrive、SharePoint等；预览/租户治理条件', 'doc_url': 'https://learn.microsoft.com/microsoft-365/admin/manage/apps/governance'},
    {'service_id': 'slack', 'name': 'Slack', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '应用及工作区授权', 'scope_notes': 'Slack MCP已发布，独立客户端准入与权限需查', 'doc_url': 'https://slack.com/help/articles/48855576908307-Guide-to-the-Slack-MCP-server'},
    {'service_id': 'svc_55eedafc', 'name': '中国电信', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '通信', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '合作方appId', 'scope_notes': '天翼账号身份授权；不等于话费套餐操作', 'doc_url': 'https://mcpcoverage.com/'},
    {'service_id': 'svc_65b866db', 'name': '天猫', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '购物', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '开发者权限', 'scope_notes': '共享淘宝开放平台线索，消费端权限需单验', 'doc_url': 'https://developer.alibaba.com/docs/doc.htm?articleId=104559&docType=1&treeId=458'},
    {'service_id': 'svc_daec3e0d', 'name': '得到大脑', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '知识管理', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前会员 MCP 线索', 'doc_url': 'https://doc.biji.com/'},
    {'service_id': 'weibo', 'name': '微博', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '找到官方文档入口，正文不可读。', 'doc_url': 'https://open.weibo.com/cli/manual/mcp'},
    {'service_id': '100_fd7ba494', 'name': '快递100', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '物流', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'Key或公开额度待核', 'scope_notes': '物流查询及运费估算', 'doc_url': 'https://api.kuaidi100.com/'},
    {'service_id': 'douyin', 'name': '抖音', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '社区搜索', 'preset': 'cn', 'auth_mode': 'native_cli', 'auth_spec': 'client_token / access_token', 'scope_notes': '官方服务广场支持自建客户端；具体搜索工具按审核开通。', 'doc_url': 'https://partner.open-douyin.com/docs/resource/zh-CN/dop/ability/mcp-service/mcp-service-desc'},
    {'service_id': 'taobao', 'name': '淘宝', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '购物', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '开发者权限', 'scope_notes': '开放平台有MCP收费及审批；消费端桌面版据二手监测暂停；不等于买家订单接口', 'doc_url': 'https://developer.alibaba.com/docs/doc.htm?articleId=122221&docType=1&treeId=843'},
    {'service_id': 'svc_2fd6224f', 'name': '瑞幸咖啡', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '餐饮', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '用户Token', 'scope_notes': '到店自取下单线索，官方文档未能读取正文', 'doc_url': 'https://open.lkcoffee.com/docs'},
    {'service_id': 'svc_c70bc3fd', 'name': '生财有术', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '知识管理', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前会员 MCP 线索', 'doc_url': 'https://scys.com/'},
    {'service_id': 'meituan', 'name': '美团', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '本地生活', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '商家或合作方权限', 'scope_notes': '商家侧MCP；跑腿官方接入线索；普通外卖下单未确认', 'doc_url': 'https://developer.meituan.com/ai-hub/mcp-list'},
    {'service_id': 'svc_91f79879', 'name': '美图秀秀', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '设计', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前官方 MCP 线索', 'doc_url': 'https://www.miraclevision.com/'},
    {'service_id': 'svc_b0993a34', 'name': '腾讯微云', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '网盘', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人 MCP Token', 'scope_notes': '腾讯自托管 Agent 注册表明确列为官方远程 MCP，文件列表、传输与管理；微云自身文档及独立准入待验。', 'doc_url': 'https://www.weiyun.com/act/openclaw'},
    {'service_id': 'svc_34050284', 'name': '转转', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '购物', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人Token', 'scope_notes': '二手商品搜索、只读', 'doc_url': 'https://open.zhuanzhuan.com/'},
    {'service_id': 'dingtalk', 'name': '钉钉', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '开放平台应用权限待核', 'scope_notes': '找到官方 MCP 文档入口，正文不可读。', 'doc_url': 'https://open.dingtalk.com/document/ai-dev/dingtalk-server-api-mcp-overview'},
    {'service_id': 'svc_cb85313d', 'name': '问卷星', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前 MCP 线索', 'doc_url': 'https://github.com/wjxcom/wjx-ai-kit'},
    {'service_id': 'svc_1a6a5e81', 'name': '问卷网', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '办公', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前 MCP 线索', 'doc_url': 'https://mcp.wenjuan.com'},
    {'service_id': 'svc_23517901', 'name': '顺丰同城', 'tier': 'B', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '物流', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前官方 MCP 线索；接口未重新核验', 'doc_url': 'https://www.sf-intra-city.com/'},
    {'service_id': 'qq_mail', 'name': 'QQ邮箱', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '通讯', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '邮箱授权码', 'scope_notes': 'IMAP/SMTP授权邮件读写', 'doc_url': 'https://github.com/zackchewa/awesome-china-mcp'},
    {'service_id': 'qq_music', 'name': 'QQ音乐', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人 API Key', 'scope_notes': '腾讯连接器注册表列出搜歌、排行榜、歌单与听歌报告；播放控制未证实。', 'doc_url': 'https://y.qq.com/n/ryqq_v2/qqmusic_skills'},
    {'service_id': 'v2ex', 'name': 'V2EX', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'Personal Access Token', 'scope_notes': '官方 REST API 2.0 Beta 支持节点、主题、回复等。', 'doc_url': 'https://v2ex.com/help/api'},
    {'service_id': 'jd', 'name': '京东', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '购物', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '联盟AppKey', 'scope_notes': '联盟商品检索、优惠与转链；关键词搜索需申请', 'doc_url': 'https://union.jd.com/'},
    {'service_id': 'wecom', 'name': '企业微信', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '办公', 'preset': 'cn', 'auth_mode': 'browser_handoff', 'auth_spec': '企业微信账号扫码，机器人凭证可选；按组织权限', 'scope_notes': '官方 MIT CLI；邮件、文档、表格、待办、日程、会议、微盘、通讯录及机器人消息；官方插件可参考，通用 MCP 未确认。封装不依赖用户安装 Skill。', 'doc_url': 'https://github.com/WecomTeam/wecom-cli'},
    {'service_id': 'svc_daec7514', 'name': '元典法律', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '法律信息', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'API Key', 'scope_notes': '腾讯连接器注册表列出法规、案例等；上游授权待验。', 'doc_url': 'https://open.chineselaw.com/profile'},
    {'service_id': 'svc_56bacbd3', 'name': '公众号助手', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '官方公众号 API 存在；仅已授权公众号运营能力，不代表个人微信消息或全站内容搜索。', 'doc_url': 'https://cloud.tencent.cn/document/product/1301/100187'},
    {'service_id': 'svc_99df3be2', 'name': '夸克网盘', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '网盘', 'preset': 'cn', 'auth_mode': 'oauth', 'auth_spec': 'OAuth及部分会员', 'scope_notes': '文件搜索读写、分享', 'doc_url': 'https://www.quark.cn/documents/help/quark-drive-skill'},
    {'service_id': 'weread', 'name': '微信读书', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人 API Key', 'scope_notes': '腾讯连接器注册表列出书架、读书笔记；原始接口合同待验。', 'doc_url': 'https://weread.qq.com/r/weread-skills'},
    {'service_id': 'pinduoduo', 'name': '拼多多', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '购物', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '推手及应用凭证', 'scope_notes': '多多进宝检索、推广链接', 'doc_url': 'https://jinbao.pinduoduo.com/'},
    {'service_id': 'ctrip_wendao', 'name': '携程问道', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '出行', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人 Token', 'scope_notes': '腾讯连接器注册表列出旅行问答推荐；不等于购票。', 'doc_url': 'https://qclaw.qq.com/docs/208231741261246464.html'},
    {'service_id': 'netease_cloud_music', 'name': '网易云音乐', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '音乐', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '开放平台及用户授权', 'scope_notes': '官方CLI搜索、歌单、播放控制线索', 'doc_url': 'https://music.163.com/st/ncmcli'},
    {'service_id': 'meituan_travel', 'name': '美团旅游', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '出行', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人开发者 Token', 'scope_notes': '腾讯连接器注册表列出机酒火车票、景点及行程问答；不等于外卖下单。', 'doc_url': 'https://developer.meituan.com/hotel-travel-skill'},
    {'service_id': 'ima_2032b17a', 'name': '腾讯 IMA', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '知识管理', 'preset': 'cn', 'auth_mode': 'native_cli', 'auth_spec': 'API Key + Client ID', 'scope_notes': '腾讯连接器注册表列出笔记和知识库搜索、读写；上游合同待验。', 'doc_url': 'https://ima.qq.com/agent-interface'},
    {'service_id': 'svc_472cc0ca', 'name': '腾讯新闻', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '社区搜索', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人 API Key', 'scope_notes': '腾讯连接器注册表列出新闻搜索、热点；上游合同待验。', 'doc_url': 'https://news.qq.com/exchange?scene=appkey'},
    {'service_id': 'svc_1273b19c', 'name': '萤石云视频', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。', 'doc_url': 'https://open.ys7.com/cn/s/supportcenter'},
    {'service_id': 'hd_7284f87a', 'name': '萤石云视频HD', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。', 'doc_url': 'https://open.ys7.com/cn/s/supportcenter'},
    {'service_id': 'svc_adc6642d', 'name': '萤石商业智居', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。', 'doc_url': 'https://open.ys7.com/cn/s/supportcenter'},
    {'service_id': 'svc_99c226e5', 'name': '萤石大师', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。', 'doc_url': 'https://open.ys7.com/cn/s/supportcenter'},
    {'service_id': 'svc_4cf8feac', 'name': '萤石工作室', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。', 'doc_url': 'https://open.ys7.com/cn/s/supportcenter'},
    {'service_id': 'svc_cc3c2d7e', 'name': '萤石智家', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。', 'doc_url': 'https://open.ys7.com/cn/s/supportcenter'},
    {'service_id': 'svc_d96dc2de', 'name': '萤石派', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。', 'doc_url': 'https://open.ys7.com/cn/s/supportcenter'},
    {'service_id': 'fliggy', 'name': '飞猪', 'tier': 'C', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '出行', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': 'API Key', 'scope_notes': '腾讯连接器注册表列出旅游搜索官方平台；外部 MCP 合同未核。', 'doc_url': 'https://flyai.open.fliggy.com/'},
    {'service_id': 'train_12306', 'name': '12306', 'tier': 'D', 'role': 'native_service', 'provenance': 'community_mcp', 'category': '出行', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '接口实际限制待验', 'scope_notes': '第三方车票、车站及中转查询，不代表官方购票能力。', 'doc_url': 'https://github.com/Joooook/12306-mcp'},
    {'service_id': 'bilibili', 'name': 'B站', 'tier': 'D', 'role': 'native_service', 'provenance': 'community_mcp', 'category': '社区搜索', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '具体上游认证待核', 'scope_notes': '第三方项目声明搜索视频、用户、直播、专栏和弹幕。', 'doc_url': 'https://github.com/huccihuang/bilibili-mcp-server'},
    {'service_id': 'xiaohongshu', 'name': '小红书', 'tier': 'D', 'role': 'native_service', 'provenance': 'community_mcp', 'category': '社区', 'preset': 'cn', 'auth_mode': 'oauth', 'auth_spec': '官方 OAuth 仅基础资料；第三方各自鉴权', 'scope_notes': '官方外部 OAuth 当前仅 basic_info；用户笔记读写及详细档案仍在规划。全站检索未证实；非官方候选不得默认启用浏览器或未授权数据源。', 'doc_url': 'https://openaccount.xiaohongshu.com/docs/scope'},
    {'service_id': 'kuaishou', 'name': '快手', 'tier': 'D', 'role': 'native_service', 'provenance': 'community_mcp', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '第三方供应商凭证', 'scope_notes': '第三方数据服务列出快手 MCP；未核实具体能力和上游授权。', 'doc_url': 'https://qovia.ai/zh/docs/mcp'},
    {'service_id': 'xianyu', 'name': '闲鱼', 'tier': 'D', 'role': 'native_service', 'provenance': 'community_mcp', 'category': '待核', 'preset': 'cn', 'auth_mode': 'browser_handoff', 'auth_spec': '用户登录', 'scope_notes': '第三方只读浏览器 MCP，依赖本地 Chrome 登录态，不支持下单。', 'doc_url': 'https://github.com/Subwoofer91/xianyu-mcp'},
    {'service_id': 'acfun', 'name': 'AcFun', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'adobe_workfront', 'name': 'Adobe Workfront', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '办公', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'alltrails', 'name': 'AllTrails', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '徒步路线；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'audible', 'name': 'Audible', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '有声书推荐；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'aws', 'name': 'AWS', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'azure', 'name': 'Azure', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'boss_476d1bfb', 'name': 'BOSS直聘', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'box', 'name': 'Box', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '文件；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'cal_com', 'name': 'Cal.com', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '日程预约；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'canva', 'name': 'Canva', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '设计；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'cloudflare', 'name': 'Cloudflare', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'craft', 'name': 'Craft', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '知识管理', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'docusign', 'name': 'Docusign', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '电子签名；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'elevenlabs', 'name': 'ElevenLabs', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '创作', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'evernote', 'name': 'Evernote', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '知识管理', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'expedia', 'name': 'Expedia', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '旅行推荐；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'firebase', 'name': 'Firebase', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'fresha', 'name': 'Fresha', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '本地生活', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'gamma', 'name': 'Gamma', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '演示文稿；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'gitlab', 'name': 'GitLab', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'glovo', 'name': 'Glovo', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '餐饮', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'grafana', 'name': 'Grafana', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'granola', 'name': 'Granola', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '会议笔记；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'hugging_face', 'name': 'Hugging Face', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '研究', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'ifttt', 'name': 'IFTTT', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '自动化', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'instacart', 'name': 'Instacart', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '食品采购；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'kaggle', 'name': 'Kaggle', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '研究', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'kakao_map', 'name': 'Kakao Map', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '地图', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'kimi', 'name': 'Kimi', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'kwai', 'name': 'Kwai', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'linear', 'name': 'Linear', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '办公', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'lucid', 'name': 'Lucid', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '图表；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'monday_com', 'name': 'monday.com', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '办公', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'mongodb', 'name': 'MongoDB', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'naver', 'name': 'NAVER', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '搜索及购物', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'neon', 'name': 'Neon', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'netlify', 'name': 'Netlify', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'o_reilly_27ddaf03', 'name': 'O’Reilly', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '学习', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'posthog', 'name': 'PostHog', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'qq_e5035556', 'name': 'QQ农场', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'qq_6e71d9e4', 'name': 'QQ同步助手', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'qq_46b2f49d', 'name': 'QQ浏览器', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'qq_e057d40b', 'name': 'QQ游戏', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'qq_add41979', 'name': 'QQ输入法', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'qq_6aa693f3', 'name': 'QQ阅读', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'qq_hd_10d37640', 'name': 'QQ音乐HD', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'qq_b58dbc59', 'name': 'QQ飞车', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'railway', 'name': 'Railway', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'readwise', 'name': 'Readwise', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '阅读笔记；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'reddit', 'name': 'Reddit', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '公共社区', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'redis', 'name': 'Redis', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'sentry', 'name': 'Sentry', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'signnow', 'name': 'SignNow', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '办公', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'sketchup', 'name': 'SketchUp', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '三维建模；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'snackvideo', 'name': 'SnackVideo', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'spotify', 'name': 'Spotify', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '音乐与播客；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'strava', 'name': 'Strava', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '运动记录；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'stubhub', 'name': 'StubHub', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '演出票务；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'supabase', 'name': 'Supabase', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'taptap', 'name': 'TapTap', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'ticketmaster', 'name': 'Ticketmaster', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '娱乐', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'tripadvisor', 'name': 'Tripadvisor', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '酒店评论及景点；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'trivago', 'name': 'Trivago', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '住宿比价；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'uber', 'name': 'Uber', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '叫车估价；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'uber_eats', 'name': 'Uber Eats', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '餐厅与外卖；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'uc_4469d602', 'name': 'UC浏览器', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'udemy_business', 'name': 'Udemy Business', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '学习', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'vercel', 'name': 'Vercel', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '开发', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'viator', 'name': 'Viator', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '当地活动；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'whimsical', 'name': 'Whimsical', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '流程图；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'workbuddy', 'name': 'WorkBuddy', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'wrike', 'name': 'Wrike', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '办公', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'x', 'name': 'X', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '公共社区', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'youtube', 'name': 'YouTube', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '媒体', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'zapier', 'name': 'Zapier', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '自动化', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验', 'doc_url': None},
    {'service_id': 'zomato', 'name': 'Zomato', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_mcp', 'category': '国际服务', 'preset': 'global', 'auth_mode': 'manual', 'auth_spec': '独立客户端支持、账户授权及合作限制待核', 'scope_notes': '餐饮；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。', 'doc_url': 'https://github.com/VoltAgent/official-mcp-servers'},
    {'service_id': 'svc_d420af86', 'name': '一甜相机', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_c912e498', 'name': '中国移动', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_5c788746', 'name': '中国联通', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_61b1de3a', 'name': '书旗小说', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_2300febd', 'name': '优酷', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_03bc5a1e', 'name': '元宝', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'k_4e045789', 'name': '全民K歌', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_9cc9b8f5', 'name': '千问', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'ai_b591ae51', 'name': '千问AI穿戴', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_b9a6f704', 'name': '去哪儿', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_37503e09', 'name': '口碑', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'ai_0721c1d2', 'name': '可灵AI', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_68f32038', 'name': '和平精英', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_56b2c4aa', 'name': '和平营地', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_1a1c4825', 'name': '哈啰', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_941c1236', 'name': '唯品会', 'tier': 'E', 'role': 'native_service', 'provenance': 'community_mcp', 'category': '购物', 'preset': 'cn', 'auth_mode': 'browser_handoff', 'auth_spec': '扫码', 'scope_notes': '商品搜索、详情及促销；无下单实证', 'doc_url': 'https://mcpcoverage.com/'},
    {'service_id': 'svc_1b07c9ab', 'name': '喜番', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_3c728909', 'name': '回森', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_339cf7e0', 'name': '地下城与勇士：起源', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_c74a70f0', 'name': '大众点评', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_c4285f14', 'name': '大麦', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_a85bf834', 'name': '夸克', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_53d1c8ba', 'name': '应用宝', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_987e46fe', 'name': '微信小店助手', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_9d6007c5', 'name': '微信输入法', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_0b2530a9', 'name': '心悦俱乐部', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_ffbda603', 'name': '快影', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_5e655e1d', 'name': '快手免费小说', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_8d921e8f', 'name': '快手极速版', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_a7149d79', 'name': '快手直播伴侣', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_43777f11', 'name': '快手轻量版', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_11c0462a', 'name': '快看点', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_904659ee', 'name': '懒人听书', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_15f17d00', 'name': '懒人听书大字版', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_9cb81e5d', 'name': '掌上英雄联盟', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_278f2d45', 'name': '搜狗浏览器极速版', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_6053c9fa', 'name': '搜狗输入法', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'ctrip', 'name': '携程', 'tier': 'E', 'role': 'native_service', 'provenance': 'community_mcp', 'category': '出行', 'preset': 'cn', 'auth_mode': 'api_key', 'auth_spec': '个人授权码', 'scope_notes': '问道授权码；机票铁路查询线索，预订未证实', 'doc_url': 'https://mcpcoverage.com/'},
    {'service_id': 'svc_0a8b14da', 'name': '欢乐斗地主', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_4b527522', 'name': '滴滴企业版', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_6877cac0', 'name': '火影忍者', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_8c17c151', 'name': '点淘', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_e6509ae9', 'name': '猫眼', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_eafd1e76', 'name': '王者荣耀', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_5b69d89a', 'name': '王者荣耀世界', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_73a66bac', 'name': '王者营地', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_bb8b6aee', 'name': '盒马', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_8f6a583b', 'name': '穿越火线-枪战王者', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_ba1a06d7', 'name': '米家', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_3927d530', 'name': '美团众包', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_94348223', 'name': '美团优选', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_58c2261e', 'name': '美团外卖', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_972ec9fa', 'name': '美团打车', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_3ffb6825', 'name': '美团接单宝', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_d338812b', 'name': '美团民宿', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_c4dc7301', 'name': '美团直播助手', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_d632d589', 'name': '美团骑手', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_4cfdbd39', 'name': '脉脉', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_ebe0b4e8', 'name': '腾讯云音视频', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_1b4a2654', 'name': '腾讯体育', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_7dc79c0b', 'name': '腾讯先锋', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_d4995ac2', 'name': '腾讯动漫', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_0d149a54', 'name': '腾讯医典', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_859c10c3', 'name': '腾讯微视', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_a3f9e0a7', 'name': '腾讯手机管家', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_9b028286', 'name': '腾讯手游加速器', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_9f442b61', 'name': '腾讯搜活帮', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_02014184', 'name': '腾讯日历', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_aca7003b', 'name': '腾讯相册管家', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_1f61a4f2', 'name': '腾讯翻译君', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_25d3b67c', 'name': '腾讯视频', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_63da26f7', 'name': '航旅纵横', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_469e8ec0', 'name': '英雄联盟手游', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_69bc99ad', 'name': '菜鸟', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_a2325abb', 'name': '虎牙直播', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_9464910a', 'name': '起点读书', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_e7a7861a', 'name': '超级课程表', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_a336b0cf', 'name': '逆战：未来', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_8944a082', 'name': '酷我音乐', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_90b2bc03', 'name': '酷狗概念版', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_9b649bd0', 'name': '酷狗直播', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_d49323ea', 'name': '酷狗铃声', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_445c5756', 'name': '酷狗音乐', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'svc_ec2361d2', 'name': '钓鱼人', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'aliyun', 'name': '阿里云', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'eleme', 'name': '饿了么', 'tier': 'E', 'role': 'native_service', 'provenance': 'official_sdk', 'category': '待核', 'preset': 'cn', 'auth_mode': 'manual', 'auth_spec': '待核', 'scope_notes': '待核', 'doc_url': None},
    {'service_id': 'deepseek', 'name': 'DeepSeek', 'tier': 'EXCLUDED', 'role': 'model_backend', 'provenance': 'excluded', 'category': '模型后端，独立注册', 'preset': 'global', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '模型后端，独立注册', 'doc_url': None},
    {'service_id': 'dsh_shopping_reference', 'name': 'DSH 三平台购物适配器', 'tier': 'EXCLUDED', 'role': 'reference_adapter', 'provenance': 'excluded', 'category': '参考实现，非独立服务', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '参考实现，非独立服务', 'doc_url': None},
    {'service_id': 'qq', 'name': 'QQ', 'tier': 'EXCLUDED', 'role': 'channel_only', 'provenance': 'excluded', 'category': '仅交互渠道', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '仅交互渠道', 'doc_url': None},
    {'service_id': 'qzone', 'name': 'QQ空间', 'tier': 'EXCLUDED', 'role': 'private_social_excluded', 'provenance': 'excluded', 'category': '不操控私人社交平台', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '不操控私人社交平台', 'doc_url': None},
    {'service_id': 'icbc', 'name': '中国工商银行', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'icbc_hq', 'name': '中国工商银行总行', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'icbc_sz_life', 'name': '工行深圳分行（融e生活）', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'icbc_asia', 'name': '工银亚洲', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'wechat', 'name': '微信', 'tier': 'EXCLUDED', 'role': 'channel_only', 'provenance': 'excluded', 'category': '仅交互渠道', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '仅交互渠道', 'doc_url': None},
    {'service_id': 'cmb', 'name': '招商银行', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'zhinanzhen_stock', 'name': '指南针股票', 'tier': 'EXCLUDED', 'role': 'financial_public_info_deferred', 'provenance': 'excluded', 'category': '仅公开资讯候选，暂缓', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '仅公开资讯候选，暂缓', 'doc_url': None},
    {'service_id': 'cmb_life', 'name': '掌上生活', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'tantan', 'name': '探探', 'tier': 'EXCLUDED', 'role': 'private_social_excluded', 'provenance': 'excluded', 'category': '不操控私人社交平台', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '不操控私人社交平台', 'doc_url': None},
    {'service_id': 'alipay_personal_finance', 'name': '支付宝', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'xiaoyuan_anxinfu', 'name': '校园安心付', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'tencent_licaotong', 'name': '腾讯理财通', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'tencent_zixuangu', 'name': '腾讯自选股', 'tier': 'EXCLUDED', 'role': 'financial_public_info_deferred', 'provenance': 'excluded', 'category': '仅公开资讯候选，暂缓', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '仅公开资讯候选，暂缓', 'doc_url': None},
    {'service_id': 'cqrcb', 'name': '重庆农商行', 'tier': 'EXCLUDED', 'role': 'financial_excluded', 'provenance': 'excluded', 'category': '排除金融账户及交易', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '排除金融账户及交易', 'doc_url': None},
    {'service_id': 'momo', 'name': '陌陌', 'tier': 'EXCLUDED', 'role': 'private_social_excluded', 'provenance': 'excluded', 'category': '不操控私人社交平台', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '不操控私人社交平台', 'doc_url': None},
    {'service_id': 'xueqiu', 'name': '雪球', 'tier': 'EXCLUDED', 'role': 'financial_public_info_deferred', 'provenance': 'excluded', 'category': '仅公开资讯候选，暂缓', 'preset': 'cn', 'auth_mode': 'excluded', 'auth_spec': 'excluded', 'scope_notes': '仅公开资讯候选，暂缓', 'doc_url': None},
)


def _incremental_service(
    service_id: str,
    name: str,
    official_owner: str,
    category: str,
    doc_url: str,
    scope_notes: str,
    *,
    preset: str = "global",
    tier: str = "E",
    provenance: str = "unverified_candidate",
    auth_mode: str = "manual",
    auth_spec: str = "Partner access under investigation",
    **metadata: Any,
) -> dict[str, Any]:
    return {
        "service_id": service_id, "name": name, "official_owner": official_owner,
        "category": category, "doc_url": doc_url, "scope_notes": scope_notes,
        "tier": tier, "provenance": provenance, "preset": preset, "role": "native_service",
        "auth_mode": auth_mode, "auth_spec": auth_spec,
        "record_origin": INCREMENTAL_RECORD_ORIGIN,
        **metadata,
    }


INCREMENTAL_SERVICE_RECORDS = (
    _incremental_service(
        "apple_maps", "Apple Maps", "Apple", "地图",
        "https://developer.apple.com/documentation/applemapsserverapi",
        "MapKit and Maps Server API for places and routes. Coverage varies by feature and market.",
        tier="C", provenance="official_sdk", auth_mode="developer_token",
        auth_spec="Maps token for MapKit JS and Maps Server API",
        supported_regions=("GLOBAL",), account_eligibility=("apple_developer",),
        commercial_terms_url="https://developer.apple.com/support/terms/apple-developer-program-license-agreement/",
    ),
    _incremental_service(
        "weatherkit", "WeatherKit", "Apple", "天气",
        "https://developer.apple.com/weatherkit/",
        "WeatherKit framework and REST API. Forecast and alert availability varies by location.",
        tier="C", provenance="official_sdk", auth_mode="developer_token",
        auth_spec="Apple Developer Program membership and WeatherKit capability enabled",
        supported_regions=("GLOBAL",), account_eligibility=("apple_developer_program_member",),
        commercial_terms_url="https://developer.apple.com/support/terms/apple-developer-program-license-agreement/",
    ),
    _incremental_service(
        "visa_vic", "Visa Intelligent Commerce", "Visa", "支付",
        "https://developer.visa.com/docs/visa-intelligent-commerce",
        "Official VIC APIs. Market and eligible card coverage are subject to Visa onboarding. HK and KR are pilot markets.",
        tier="C", provenance="official_sdk", auth_mode="partner_onboarding",
        auth_spec="Visa developer account for sandbox, Visa approval and certification for production",
        supported_regions=("HK", "KR"), account_eligibility=("visa_developer", "approved_visa_participant"),
        commercial_approval_required=True, execution_boundary=_PAYMENT_BOUNDARY,
    ),
    _incremental_service(
        "visa_agent_mcp", "Visa Agent MCP", "Visa", "支付",
        "https://developer.visa.com/mcp-docs",
        "Official product-specific runtime MCP. Entitlements and market coverage vary by product and environment.",
        tier="B", provenance="official_mcp", auth_mode="partner_onboarding",
        auth_spec="Visa Developer project with product-specific access and production certification where applicable",
        account_eligibility=("visa_developer", "approved_visa_participant"),
        commercial_approval_required=True, execution_boundary=_PAYMENT_BOUNDARY,
    ),
    _incremental_service(
        "visa_developer_mcp", "Visa Developer MCP", "Visa", "支付开发文档",
        "https://developer.visa.com/resources/mcp-get-started",
        "Read-only discovery of public developer documentation and API schemas.",
        tier="A", provenance="official_mcp", auth_mode="public_unauthenticated",
        auth_spec="Public developer documentation", account_eligibility=("public",),
        supported_regions=("GLOBAL",), commercial_approval_required=False, execution_boundary=_PAYMENT_BOUNDARY,
    ),
    _incremental_service(
        "mastercard_agent_pay", "Mastercard Agent Pay", "Mastercard", "支付",
        "https://www.mastercard.com/global/en/business/artificial-intelligence/mastercard-agent-pay.html",
        "Official agentic payments product. Integration and market eligibility require Mastercard confirmation.",
        auth_mode="partner_onboarding", auth_spec="Mastercard partner onboarding and Know Your Agent registration",
        account_eligibility=("approved_mastercard_participant",),
        commercial_approval_required=True, execution_boundary=_PAYMENT_BOUNDARY,
    ),
    _incremental_service(
        "mastercard_agent_connect", "Mastercard Agent Connect", "Mastercard", "支付",
        "https://www.mastercard.com/global/en/business/artificial-intelligence/mastercard-agent-connect.html",
        "Agentic commerce network for merchant discovery and checkout. Country-level access is pending investigation.",
        account_eligibility=("approved_mastercard_participant",),
        commercial_approval_required=True, execution_boundary=_PAYMENT_BOUNDARY,
    ),
    _incremental_service(
        "mastercard_ap4m", "Mastercard Agent Pay for Machines", "Mastercard", "支付",
        "https://www.mastercard.com/global/en/business/payments/consumer-payments/next-gen-payments/digital-asset-solutions/cloudflare-connect-2026.html",
        "Early-access machine payments candidate. Enabled markets and participant scope require confirmation.",
        account_eligibility=("approved_early_access_participant",),
        commercial_approval_required=True, execution_boundary=_PAYMENT_BOUNDARY,
    ),
    _incremental_service(
        "mastercard_developers_mcp", "Mastercard Developers MCP", "Mastercard", "支付开发文档",
        "https://github.com/Mastercard/developers-agent-toolkit",
        "Read-only developer documentation and API discovery. MIT applies to the published toolkit source.",
        tier="A", provenance="official_mcp", auth_mode="public_unauthenticated",
        auth_spec="Public developer documentation", account_eligibility=("public",),
        supported_regions=("GLOBAL",), license_spdx="MIT", commercial_approval_required=False,
        execution_boundary=_PAYMENT_BOUNDARY,
    ),
    _incremental_service(
        "tencent_cloud_compute", "Tencent Cloud Compute", "Tencent Cloud", "云计算",
        "https://www.tencentcloud.com/document/product/213",
        "Official Cloud Virtual Machine (CVM) APIs and SDKs. Available zones depend on the account and product.",
        tier="C", provenance="official_sdk", auth_mode="api_key", auth_spec="Tencent Cloud account and CAM permissions",
        supported_regions=("CN", "HK", "SG", "KR", "US"), account_eligibility=("tencent_cloud_account",),
    ),
    _incremental_service(
        "foodpanda", "foodpanda", "foodpanda", "外卖",
        "https://www.foodpanda.com/vendor-privacy-policy/",
        "Vendor onboarding evidence. Consumer ordering integration is under investigation.",
        supported_regions=("BD", "HK", "KH", "LA", "MM", "MY", "PH", "PK", "SG", "TW"),
        blocked_regions=("CN",), account_eligibility=("merchant_partner",),
        commercial_approval_required=True, execution_boundary=_DELIVERY_BOUNDARY,
    ),
    _incremental_service(
        "grabfood", "GrabFood", "Grab", "外卖",
        "https://www.grab.com/sg/food/",
        "Consumer delivery and merchant onboarding. Third-party consumer ordering is under investigation.",
        supported_regions=("ID", "KH", "MM", "MY", "PH", "SG", "TH", "VN"),
        blocked_regions=("CN",), account_eligibility=("merchant_partner",),
        commercial_approval_required=True, execution_boundary=_DELIVERY_BOUNDARY,
    ),
    _incremental_service(
        "taobao_shangou", "淘宝闪购", "Alibaba Group", "外卖",
        "https://home.alibabagroup.com/en-US/about-alibaba-businesses-1894256634985709568",
        "Taobao Instant Commerce product. Third-party consumer ordering and partner access are under investigation.",
        preset="cn", supported_regions=("CN",), execution_boundary=_DELIVERY_BOUNDARY,
    ),
    _incremental_service(
        "jd_waimai", "京东外卖", "JD.com", "外卖",
        "https://ir.jd.com/node/12441",
        "JD Food Delivery product. Third-party consumer ordering and partner access are under investigation.",
        preset="cn", supported_regions=("CN",), execution_boundary=_DELIVERY_BOUNDARY,
    ),
)


_BASE_SERVICE_METADATA: dict[str, dict[str, Any]] = {
    "didi": {
        "official_owner": "DiDi", "supported_regions": ("CN",),
        "account_eligibility": ("beta_user", "pro_developer", "pro_plus_enterprise"),
    },
    "amap": {
        "official_owner": "AMap", "supported_regions": ("CN",),
        "account_eligibility": ("developer", "ride_hailing_partner"),
        "commercial_approval_required": True,
        "commercial_terms_url": "https://developer.amap.com/pages/terms/",
    },
    "tencent_maps": {"official_owner": "Tencent", "supported_regions": ("CN",), "account_eligibility": ("developer",)},
    "google_maps": {
        "official_owner": "Google", "supported_regions": ("GLOBAL",), "blocked_regions": ("CN",),
        "account_eligibility": ("google_cloud_project",),
    },
    "meituan": {
        "official_owner": "Meituan", "supported_regions": ("CN",),
        "account_eligibility": ("merchant_partner",), "commercial_approval_required": True,
    },
    "svc_58c2261e": {
        "official_owner": "Meituan", "aliases": ("meituan_waimai",), "supported_regions": ("CN",),
        "account_eligibility": ("merchant_partner",), "commercial_approval_required": True,
        "commercial_terms_url": "https://developer.meituan.com/isv/waimai?location=foodManagement",
        "execution_boundary": _DELIVERY_BOUNDARY,
    },
    "uber_eats": {
        "official_owner": "Uber", "blocked_regions": ("CN", "HK", "KR"),
        # Markets listed by https://www.ubereats.com/location.
        "supported_regions": (
            "AR", "AU", "BE", "CA", "CH", "CL", "CR", "DE", "DK", "DO", "EC", "ES", "FI", "FR", "GB", "GT",
            "IE", "IT", "JP", "KE", "LK", "LU", "MX", "NL", "NO", "NZ", "PA", "PL", "PT", "SE", "SV", "TR",
            "TW", "US", "ZA",
        ),
        "execution_boundary": _DELIVERY_BOUNDARY,
    },
}

_ATTRIBUTION_BY_PROVENANCE = {
    "official_mcp": "official_first_party",
    "official_sdk": "official_sdk_wrapped",
    "community_mcp": "community_unofficial",
    "unverified_candidate": "unverified_candidate",
    "excluded": "excluded",
}


def _project_service_record(raw: dict[str, Any]) -> dict[str, Any]:
    rec = {
        "record_origin": "v18_base_277",
        "aliases": (),
        "official_owner": None,
        "license_spdx": None,
        "commercial_terms_url": None,
        "commercial_approval_required": None,
        "supported_regions": (),
        "blocked_regions": (),
        "account_eligibility": (),
        "execution_boundary": "standard_mcp",
        **raw,
        **_BASE_SERVICE_METADATA.get(raw["service_id"], {}),
    }
    if rec["tier"] == "E" and rec["provenance"] in ("official_mcp", "official_sdk"):
        rec["provenance"] = "unverified_candidate"
    rec["attribution_tier"] = _ATTRIBUTION_BY_PROVENANCE[rec["provenance"]]
    return rec


def bridge_authority_adapter(
    host_authority_adapter: Any | None,
    *,
    registry: NativeServiceRegistry | None = None,
    host_ref: str | None = None,
) -> dict[str, Any]:
    """Module-level helper projecting HostAuthorityAdapter grant/revocation state into NativeServiceRegistry."""
    target = registry or NativeServiceRegistry()
    summary = target.bridge_authority_adapter(host_authority_adapter, host_ref=host_ref)
    summary["registry"] = target
    return summary


def export_277_service_disposition(
    registry: NativeServiceRegistry | None = None,
    *,
    candidates_md_path: str | Path | None = None,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Module-level helper exporting all 277 candidate services into concrete dispositions."""
    target = registry or NativeServiceRegistry()
    return target.export_277_service_disposition(
        candidates_md_path=candidates_md_path,
        repo_root=repo_root,
    )


def probe_local_or_anonymous_services(
    registry: NativeServiceRegistry | None = None,
    *,
    principal: str = "host",
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    include_saas_wait_auth: bool = True,
    repo_root: str | Path | None = None,
    check_remote_entries: bool = False,
) -> dict[str, Any]:
    """Module-level helper safely probing host read-only tools and marking SaaS services WAIT_AUTH."""
    target = registry or NativeServiceRegistry()
    return target.probe_local_or_anonymous_services(
        principal=principal,
        runner=runner,
        include_saas_wait_auth=include_saas_wait_auth,
        repo_root=repo_root,
        check_remote_entries=check_remote_entries,
    )


def write_277_services_disposition_receipt(
    output_path: str | Path,
    *,
    repo_root: str | Path | None = None,
    check_remote_entries: bool = True,
    principal: str = "host",
) -> dict[str, Any]:
    """Export current-candidate_sha-bound `v18_rc02_277_services_disposition.json` atomically."""
    registry = NativeServiceRegistry()
    disp = registry.export_277_service_disposition(repo_root=repo_root)
    probe = registry.probe_local_or_anonymous_services(
        principal=principal,
        repo_root=repo_root,
        check_remote_entries=check_remote_entries,
    )
    payload = {
        "schema": "v18-rc02-277-services/1",
        "generated_at_utc": disp["generated_at_utc"],
        "candidate_sha": disp["candidate_sha"],
        "repo_head": disp["repo_head"],
        "total_candidates": disp["total"],
        "expected_total": disp["expected_total"],
        "source": disp["source"],
        "omitted_candidates": disp["omitted_candidates"],
        "counts": disp["counts"],
        "provenance_counts": disp["provenance_counts"],
        "local_anonymous_probe": probe,
        "records": disp["records"],
    }
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{secrets.token_hex(6)}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, dest)
    return payload


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NS01-NS02 277 Native Service Registry & RC02 receipt exporter")
    parser.add_argument("--export-rc02-receipt", type=Path, help="Output path for v18_rc02_277_services_disposition.json")
    parser.add_argument("--repo-root", type=Path, default=None, help="Repository root for candidate_sha resolution")
    parser.add_argument("--no-remote", action="store_true", help="Skip live HTTP reachability probe for anonymous entries")
    args = parser.parse_args(argv)
    if args.export_rc02_receipt is not None:
        doc = write_277_services_disposition_receipt(
            args.export_rc02_receipt,
            repo_root=args.repo_root,
            check_remote_entries=not args.no_remote,
        )
        print(json.dumps({
            "schema": doc["schema"],
            "candidate_sha": doc["candidate_sha"],
            "total_candidates": doc["total_candidates"],
            "omitted_candidates": doc["omitted_candidates"],
            "counts": doc["counts"],
            "output_path": str(args.export_rc02_receipt),
        }, ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())

