"""Main-chat callable tool projection & dispatch bridge for UnifiedPluginGateway (V17M-W01).

Provides `PluginChatToolBridge(gateway)` as the canonical seam between Mimi's main chat
runtime / orchestration consumers and `UnifiedPluginGateway`:
- `list_callable_tools(identity, *, session_id=None, run_id=None) -> dict`:
  Projects schema-bound callable tool definitions ONLY for installations where
  `enabled=True AND active_grant=True AND healthy_probe=True` and the caller's exact
  host identity holds a live, non-revoked, non-expired grant for that capability.
  Annotates visible tools with their domain and MGRS risk tier.
  Also emits a sanitized `uncallable_summary` explaining stopped/disabled/revoked/
  unprobed/unauthorized plugins without leaking raw secrets or other principals' data.
- `dispatch_chat_tool(identity, ...) -> dict`:
  Resolves the target strictly against active generation, caller identity, `HostAuthority`,
  and `RevocationFence`, and delegates ONLY through `UnifiedPluginGateway.invoke(...)`.
  E3 operations belong to Mimi Payment Gateway and are excluded from ordinary chat dispatch.
  Denied, revoked, stale, wrong-identity, disabled, or stopped calls fail closed BEFORE
  transport (`requests_sent` delta == 0) with typed `PluginContractError`.
- NEVER mutates Core `NAMED_TOOLS` or Core `CAPABILITIES`.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import re
from typing import Any

from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    CapabilityGrant,
    HostIdentityRef,
    PluginContractError,
    ReadinessEvidence,
    assert_no_model_authority_claims,
    evaluate_readiness,
    redact_secrets,
    validate_plugin_id,
)
from adapters.plugin_gateway.gateway import UnifiedPluginGateway
from adapters.plugin_gateway.inventory import CatalogCapabilityEntry, CatalogPluginEntry

CHAT_TOOL_KEY_PREFIX = "plugin"
CHAT_TOOL_KEY_SEP = "::"

_DOMAIN_TOOLS = {
    "weather": frozenset({
        "weather", "get_weather", "weather_now", "weather_info", "hourly_forecast", "daily_forecast",
    }),
    "maps_transit": frozenset({
        "maps_route", "route_plan", "search_poi", "search_places", "compute_routes", "geocode", "plan_transit",
    }),
    "mimi_life": frozenset({
        "search_offers", "compare_offers", "search_products", "search_catalog", "product_details",
        "cart_view", "cart_manage", "order_read", "ride_quote",
    }),
}
_PAYMENT_WORDS = frozenset({
    "pay", "payment", "payments", "checkout", "charge", "charges", "refund", "refunds",
    "purchase", "purchases", "payout", "payouts", "funds", "money", "settlement", "disbursement",
})
_PAYMENT_READ_PREFIXES = frozenset({"get", "list", "read", "retrieve", "search", "lookup", "estimate", "quote"})
_PAYMENT_WRITE_WORDS = frozenset({
    "authorize", "cancel", "capture", "confirm", "create", "execute", "initiate", "place",
    "process", "send", "settle", "submit", "transfer", "update", "void",
})
_PAYMENT_READ_TOOLS = frozenset({"payment_status", "refund_status", "payment_receipt"})


def _tool_words(name: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()))


def _tool_risk_tier(cap: CatalogCapabilityEntry) -> str:
    # Discovery metadata can escalate risk, but cannot turn a mutating capability into a read.
    declared = cap.meta.get("risk_tier") if isinstance(cap.meta, Mapping) else None
    words = _tool_words(cap.raw_tool_name)
    name = "_".join(words)
    payment_read = name in _PAYMENT_READ_TOOLS or (
        bool(words) and words[0] in _PAYMENT_READ_PREFIXES
        and "and" not in words and "then" not in words
        and _PAYMENT_WRITE_WORDS.isdisjoint(words[1:])
    )
    # Keep known payment operations out of ordinary tools even when discovery calls them read-only.
    payment = (
        not _PAYMENT_WORDS.isdisjoint(words)
        or name in ("place_order", "submit_order", "create_order", "confirm_order")
        or (not _PAYMENT_WORDS.isdisjoint(_tool_words(cap.raw_server_id))
            and not _PAYMENT_WRITE_WORDS.isdisjoint(words))
    )
    if declared == "E3" or (payment and (cap.mutating or declared == "E2" or not payment_read)):
        return "E3"
    if cap.mutating or declared == "E2":
        return "E2"
    return "E1" if declared == "E1" else "E0"


def _tool_domain(cap: CatalogCapabilityEntry) -> str:
    name = "_".join(_tool_words(cap.raw_tool_name))
    for domain, tools in _DOMAIN_TOOLS.items():
        if name in tools or name == domain or name.startswith(domain + "_"):
            return domain
    return "mcp" if cap.runtime_kind == "mcp" else "plugin"


def _reject_model_approval(value: Any) -> None:
    if isinstance(value, Mapping):
        if "model_approved" in value:
            raise PluginContractError("E_GRANT_DENIED", "Model arguments cannot approve a tool call")
        for item in value.values():
            _reject_model_approval(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_model_approval(item)


def make_chat_tool_key(
    plugin_id: str,
    raw_provider_id: str,
    raw_server_id: str,
    raw_tool_name: str,
) -> str:
    """Build a canonical, deterministic main-chat tool key from raw plugin capability identity."""
    return CHAT_TOOL_KEY_SEP.join(
        (CHAT_TOOL_KEY_PREFIX, plugin_id, raw_provider_id, raw_server_id, raw_tool_name)
    )


def parse_chat_tool_key(tool_key: str) -> tuple[str, str, str, str] | None:
    """Parse a canonical `plugin::<plugin_id>::<provider>::<server>::<tool>` key."""
    if not isinstance(tool_key, str) or not tool_key.strip():
        return None
    parts = tool_key.split(CHAT_TOOL_KEY_SEP)
    if len(parts) != 5 or parts[0] != CHAT_TOOL_KEY_PREFIX:
        return None
    plugin_id, raw_provider_id, raw_server_id, raw_tool_name = parts[1:]
    if not all(part.strip() for part in (plugin_id, raw_provider_id, raw_server_id, raw_tool_name)):
        return None
    return (plugin_id, raw_provider_id, raw_server_id, raw_tool_name)


def _is_grant_expired(grant: CapabilityGrant, now_dt: datetime) -> bool:
    expires_dt = datetime.fromisoformat(grant.expires_at.replace("Z", "+00:00"))
    return now_dt >= expires_dt


_CHAT_APP_CAPTURE = ContextVar("mimi_plugin_chat_app_capture", default=None)
_CHAT_APP_DISPATCH = ContextVar("mimi_plugin_chat_app_dispatch", default=None)


def dispatch_current_chat_app(args):
    """Narrow Hermes registration handler; authority comes only from the signed host context."""
    dispatch = _CHAT_APP_DISPATCH.get()
    if (dispatch is None or not isinstance(args, dict) or set(args) != {"tool_key", "arguments"}
            or not isinstance(args["tool_key"], str) or not isinstance(args["arguments"], dict)):
        return {"ok": False, "error": "chat_app_not_available"}
    try:
        return dispatch(args["tool_key"], args["arguments"])
    except PluginContractError:
        return {"ok": False, "error": "chat_app_not_available"}


@contextmanager
def mask_chat_app_capture():
    """No outer signed native turn may supply receipts to a nested unsigned turn."""
    reset = _CHAT_APP_CAPTURE.set(None)
    reset_dispatch = _CHAT_APP_DISPATCH.set(None)
    try:
        yield
    finally:
        _CHAT_APP_DISPATCH.reset(reset_dispatch)
        _CHAT_APP_CAPTURE.reset(reset)


class PluginChatToolBridge:
    """Main-chat callable tool projection and fail-closed dispatch bridge over UnifiedPluginGateway."""

    def __init__(self, gateway: UnifiedPluginGateway) -> None:
        if not isinstance(gateway, UnifiedPluginGateway):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "PluginChatToolBridge requires a UnifiedPluginGateway instance",
            )
        self.gateway = gateway

    def _active_grants_for_entry(
        self,
        entry: CatalogPluginEntry,
        hi_ref: HostIdentityRef,
        *,
        now_dt: datetime,
        required_scope: str = "tool.invoke",
        additional_scopes: frozenset[str] = frozenset(),
    ) -> tuple[dict[tuple[str, str, str], CapabilityGrant], bool]:
        """Return (active_grants_by_raw_key, saw_expired_for_identity) for the exact caller identity."""
        matched: dict[tuple[str, str, str], CapabilityGrant] = {}
        saw_expired = False
        revocation_fence = self.gateway.revocation_fence
        retired_ids = self.gateway.authority_adapter._retired_grant_ids

        for grant in list(self.gateway._active_grants.values()):
            if (
                grant.plugin_id != entry.plugin_id
                or grant.installation_id != entry.installation_id
                or grant.generation != entry.generation
            ):
                continue
            if grant.revoked or grant.grant_id in retired_ids or revocation_fence.is_grant_revoked(grant.grant_id):
                continue
            if grant.host_identity != hi_ref:
                continue
            if required_scope not in grant.scopes or not additional_scopes.issubset(grant.scopes):
                continue
            if _is_grant_expired(grant, now_dt):
                saw_expired = True
                continue
            raw_key = (grant.raw_provider_id, grant.raw_server_id, grant.raw_tool_name)
            matched.setdefault(raw_key, grant)
        return matched, saw_expired

    def _sanitize(self, payload: Any) -> Any:
        return self.gateway.credential_broker.sanitize_payload(redact_secrets(payload))

    def list_callable_tools(
        self,
        identity: Any,
        *,
        session_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Project schema-bound callable tools strictly for ready, enabled, granted plugins.

        Never mutates Core `NAMED_TOOLS` or `CAPABILITIES`, and never leaks raw secrets.
        """
        self.gateway.authority_adapter.assert_core_capabilities_untouched()
        _, hi_ref = self.gateway._resolve_identity(identity)
        now_dt = datetime.now(timezone.utc)

        callable_tools: list[dict[str, Any]] = []
        uncallable_summary: list[dict[str, Any]] = []

        for entry in self.gateway.inventory.list_plugins():
            auth_inst = self.gateway.authority_adapter.get_installation(entry.installation_id)
            auth_enabled = bool(auth_inst is not None and auth_inst.enabled)
            auth_gen_matches = bool(auth_inst is not None and auth_inst.generation == entry.generation)
            is_revoked = (
                self.gateway.revocation_fence.is_plugin_disabled(entry.plugin_id)
                or "revoked" in entry.projection_flags
            )
            is_incompatible = (not entry.compatible) or ("incompatible" in entry.projection_flags)
            is_empty_catalog = (
                entry.runtime_state == "degraded"
                and bool(entry.probe_observed_at)
                and entry.last_error is None
                and len(entry.capabilities) == 0
                and not is_revoked
                and not is_incompatible
            )
            healthy_probe = (entry.runtime_state == "ready" or is_empty_catalog) and bool(entry.probe_observed_at)

            grants_by_key, saw_expired = self._active_grants_for_entry(
                entry,
                hi_ref,
                now_dt=now_dt,
            )

            live_matched_caps: list[tuple[CatalogCapabilityEntry, CapabilityGrant, str]] = []
            payment_gateway_required = False
            for cap in entry.capabilities:
                live_cap = self.gateway.inventory.get_capability(*cap.raw_key(), plugin_id=entry.plugin_id)
                if live_cap is None or live_cap.plugin_id != entry.plugin_id:
                    continue
                if live_cap.generation != entry.generation:
                    continue
                grant = grants_by_key.get(live_cap.raw_key())
                if grant is not None:
                    risk_tier = _tool_risk_tier(live_cap)
                    if risk_tier == "E3":
                        payment_gateway_required = True
                    else:
                        live_matched_caps.append((live_cap, grant, risk_tier))

            effective_enabled = bool(entry.enabled and auth_enabled and auth_gen_matches)
            effective_active_grant = bool(entry.active_grant and len(grants_by_key) > 0)
            evidence = ReadinessEvidence(
                package_state=entry.package_state,
                enabled=effective_enabled,
                compatible=not is_incompatible,
                active_grant=effective_active_grant,
                healthy_probe=healthy_probe,
                callable_capabilities=tuple(cap.raw_tool_name for cap, _, _ in live_matched_caps),
                probe_observed_at=entry.probe_observed_at if healthy_probe else None,
                projection_flags=entry.projection_flags,
                metadata_only=False,
            )
            is_ready, _refusal = evaluate_readiness(evidence)

            if is_ready and not is_revoked and live_matched_caps:
                for cap, grant, risk_tier in sorted(live_matched_caps, key=lambda item: item[0].raw_key()):
                    tool_entry: dict[str, Any] = {
                        "tool_key": make_chat_tool_key(
                            entry.plugin_id,
                            cap.raw_provider_id,
                            cap.raw_server_id,
                            cap.raw_tool_name,
                        ),
                        "plugin_id": entry.plugin_id,
                        "raw_provider_id": cap.raw_provider_id,
                        "raw_server_id": cap.raw_server_id,
                        "raw_tool_name": cap.raw_tool_name,
                        "description": cap.description,
                        "input_schema": dict(cap.input_schema),
                        "generation": entry.generation,
                        "grant_id": grant.grant_id,
                        "runtime_kind": entry.runtime_kind,
                        "version": entry.version,
                        "installation_id": entry.installation_id,
                        "mutating": bool(cap.mutating),
                        "risk_tier": risk_tier,
                        "domain": _tool_domain(cap),
                    }
                    if cap.display_alias is not None:
                        tool_entry["display_alias"] = cap.display_alias
                    callable_tools.append(tool_entry)
                continue

            reasons: list[str] = []
            if is_revoked:
                reasons.append("revoked")
            if is_incompatible:
                reasons.append("incompatible")
            if not entry.enabled:
                reasons.append("disabled")
            elif not auth_enabled:
                reasons.append("reauth_required")
            if is_empty_catalog:
                reasons.append("empty_catalog")
            elif entry.runtime_state == "stopped":
                reasons.append("stopped")
            elif entry.runtime_state != "ready":
                reasons.append(entry.runtime_state)
            if not entry.probe_observed_at:
                reasons.append("unprobed")
            if not effective_active_grant:
                reasons.append("grant_expired" if saw_expired else "no_active_grant")
            if not reasons and payment_gateway_required:
                reasons.append("payment_gateway_required")
            if not reasons and not live_matched_caps:
                reasons.append("no_callable_capabilities")

            primary_reason = reasons[0] if reasons else "unavailable"
            err_code: str | None = None
            last_error_dict: dict[str, Any] | None = None
            if isinstance(entry.last_error, Mapping):
                last_error_dict = dict(entry.last_error)
                raw_code = entry.last_error.get("code")
                if isinstance(raw_code, str) and raw_code.strip():
                    err_code = raw_code
            unc_entry: dict[str, Any] = {
                "plugin_id": entry.plugin_id,
                "runtime_kind": entry.runtime_kind,
                "package_state": entry.package_state,
                "runtime_state": entry.runtime_state,
                "enabled": bool(entry.enabled),
                "active_grant": effective_active_grant,
                "healthy_probe": healthy_probe,
                "generation": entry.generation,
                "reason": primary_reason,
                "reasons": reasons,
                "message": (
                    f"Plugin {entry.plugin_id!r} is not callable "
                    f"({', '.join(reasons)}; runtime_state={entry.runtime_state})."
                ),
            }
            if err_code is not None:
                unc_entry["error_code"] = err_code
            if last_error_dict is not None:
                unc_entry["last_error"] = last_error_dict
            uncallable_summary.append(unc_entry)

        return self._sanitize({
            "contract_version": CONTRACT_VERSION,
            "session_id": session_id,
            "run_id": run_id,
            "tools": callable_tools,
            "uncallable_summary": uncallable_summary,
        })

    def _resolve_target(
        self,
        *,
        tool_key: str | None,
        plugin_id: str | None,
        raw_provider_id: str | None,
        raw_server_id: str | None,
        raw_tool_name: str | None,
    ) -> tuple[CatalogPluginEntry, str, str, str]:
        eff_plugin_id = plugin_id
        eff_provider = raw_provider_id
        eff_server = raw_server_id
        eff_tool = raw_tool_name

        if tool_key is not None:
            if not isinstance(tool_key, str) or not tool_key.strip():
                raise PluginContractError("E_BAD_MANIFEST", "tool_key must be a non-empty string", path="$.tool_key")
            matched_cap: CatalogCapabilityEntry | None = None
            for cap in self.gateway.inventory.list_capabilities(only_callable=False):
                if make_chat_tool_key(cap.plugin_id, cap.raw_provider_id, cap.raw_server_id, cap.raw_tool_name) == tool_key:
                    matched_cap = cap
                    break
            if matched_cap is not None:
                parsed = (
                    matched_cap.plugin_id,
                    matched_cap.raw_provider_id,
                    matched_cap.raw_server_id,
                    matched_cap.raw_tool_name,
                )
            else:
                parsed = parse_chat_tool_key(tool_key)
                if parsed is None:
                    raise PluginContractError(
                        "E_NOT_INSTALLED",
                        f"Unknown or malformed chat tool_key {tool_key!r}",
                        path="$.tool_key",
                    )

            tk_pid, tk_prov, tk_srv, tk_tool = parsed
            if eff_plugin_id is not None and eff_plugin_id != tk_pid:
                raise PluginContractError("E_GRANT_DENIED", "plugin_id does not match tool_key")
            if eff_provider is not None and eff_provider != tk_prov:
                raise PluginContractError("E_GRANT_DENIED", "raw_provider_id does not match tool_key")
            if eff_server is not None and eff_server != tk_srv:
                raise PluginContractError("E_GRANT_DENIED", "raw_server_id does not match tool_key")
            if eff_tool is not None and eff_tool != tk_tool:
                raise PluginContractError("E_GRANT_DENIED", "raw_tool_name does not match tool_key")
            eff_plugin_id, eff_provider, eff_server, eff_tool = tk_pid, tk_prov, tk_srv, tk_tool

        if not isinstance(eff_tool, str) or not eff_tool.strip():
            raise PluginContractError("E_BAD_MANIFEST", "Specify tool_key or raw_tool_name", path="$.raw_tool_name")

        entry: CatalogPluginEntry | None = None
        if eff_plugin_id is not None:
            pid = validate_plugin_id(eff_plugin_id, "$.plugin_id")
            entry = self.gateway.inventory.get_plugin(pid)
            if entry is None:
                raise PluginContractError("E_NOT_INSTALLED", f"Plugin {pid!r} is not installed")
        elif eff_server is not None:
            matches = [
                e for e in self.gateway.inventory.list_plugins()
                if e.raw_server_id == eff_server
                and (eff_provider is None or e.raw_provider_id == eff_provider)
            ]
            if not matches:
                raise PluginContractError(
                    "E_NOT_INSTALLED",
                    f"No plugin matched raw_server_id={eff_server!r} for tool {eff_tool!r}",
                )
            if len(matches) > 1:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    f"Ambiguous raw_server_id={eff_server!r}; specify tool_key or plugin_id",
                )
            entry = matches[0]
        else:
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Specify tool_key, plugin_id, or raw_server_id to dispatch chat tool",
            )

        resolved_provider = eff_provider or entry.raw_provider_id
        resolved_server = eff_server or entry.raw_server_id
        if resolved_provider != entry.raw_provider_id or resolved_server != entry.raw_server_id:
            # Verify against live capability entry if provider/server differ from plugin defaults
            cap = self.gateway.inventory.get_capability(
                resolved_provider,
                resolved_server,
                eff_tool,
                plugin_id=entry.plugin_id,
            )
            if cap is None or cap.plugin_id != entry.plugin_id:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "Requested raw provider/server identity does not match target plugin",
                )

        return entry, resolved_provider, resolved_server, eff_tool

    @contextmanager
    def capture_chat_apps(self, *, identity, session_id, run_id, current):
        """Host side channel; the call, result and session memberships use the existing gateway."""
        pending = []
        active = True

        def sink(bridge, host, session, run):
            if ((bridge, session, run) != (self, session_id, run_id) or not active or not current()):
                return None
            _, pinned_identity = self.gateway._resolve_identity(identity)
            if host != pinned_identity:
                return None

            def remember(receipt):
                if active and len(pending) < 8:
                    pending.append(receipt)
            return remember

        def finalize(link):
            if (active or link.get("native_identity") != "verified" or link.get("role") != "assistant"
                    or link.get("run_status") != "completed" or not pending
                    or (link.get("session_id"), link.get("run_id")) != (session_id, run_id)
                    or not current()):
                return []
            return [token for token in pending if self.gateway.bind_chat_app_receipt(
                identity, receipt=token, session_id=session_id, run_id=run_id,
                message_id=str(link["message_id"]),
            )]

        def dispatch(tool_key, arguments):
            if not active or not current() or len(pending) >= 8:
                return {"ok": False, "error": "chat_app_not_available"}
            entry, provider, server, tool = self._resolve_target(
                tool_key=tool_key, plugin_id=None, raw_provider_id=None, raw_server_id=None, raw_tool_name=None,
            )
            if entry.runtime_kind != "mcp":
                return {"ok": False, "error": "chat_app_not_available"}
            _, host = self.gateway._resolve_identity(identity)
            # Host selects from existing exact grants. The model supplies neither a generation
            # nor an authorization reference, and a readOnlyHint alone never qualifies.
            grants = self._active_grants_for_entry(
                entry, host, now_dt=datetime.now(timezone.utc), required_scope="ui.render",
                additional_scopes=frozenset(("tool.invoke", "resource.read")),
            )[0]
            grant = grants.get((provider, server, tool))
            if grant is None:
                return {"ok": False, "error": "chat_app_not_available"}
            invocation = self.dispatch_chat_tool(
                identity, tool_key=tool_key, arguments=arguments, session_id=session_id, run_id=run_id,
                grant_id=grant.grant_id, expected_generation=entry.generation, chat_app_only=True,
            )
            if invocation.get("chat_app_captured") is not True:
                return {"ok": False, "error": "chat_app_not_available"}
            return {"ok": True, "status": "captured"}

        reset = _CHAT_APP_CAPTURE.set(sink)
        reset_dispatch = _CHAT_APP_DISPATCH.set(dispatch)
        try:
            yield finalize
        finally:
            active = False
            _CHAT_APP_DISPATCH.reset(reset_dispatch)
            _CHAT_APP_CAPTURE.reset(reset)

    def dispatch_chat_tool(
        self,
        identity: Any,
        *,
        tool_key: str | None = None,
        plugin_id: str | None = None,
        raw_provider_id: str | None = None,
        raw_server_id: str | None = None,
        raw_tool_name: str | None = None,
        arguments: Mapping[str, Any] | None = None,
        session_id: str = "chat",
        run_id: str = "chat-run",
        grant_id: str | None = None,
        grant_ref: str | None = None,
        expected_generation: int | None = None,
        request_id: str | None = None,
        deadline_ms: int = 30_000,
        message_id: str | None = None,
        chat_app_only: bool = False,
        chat_app_receipt: str | None = None,
    ) -> dict[str, Any]:
        """Dispatch a main-chat plugin tool call strictly through `UnifiedPluginGateway.invoke(...)`.

        Enforces pre-transport identity, generation, readiness, grant, and revocation fencing
        so denied calls never touch transport (`requests_sent` delta == 0).
        Message IDs supplied here must come from the host's native chat binding, not model arguments.
        """
        self.gateway.authority_adapter.assert_core_capabilities_untouched()
        _, hi_ref = self.gateway._resolve_identity(identity)

        if arguments is not None:
            if not isinstance(arguments, Mapping):
                raise PluginContractError("E_BAD_MANIFEST", "Tool arguments must be a JSON object", path="$.arguments")
            assert_no_model_authority_claims(dict(arguments), "$.arguments")
            _reject_model_approval(arguments)

        entry, eff_provider, eff_server, eff_tool = self._resolve_target(
            tool_key=tool_key,
            plugin_id=plugin_id,
            raw_provider_id=raw_provider_id,
            raw_server_id=raw_server_id,
            raw_tool_name=raw_tool_name,
        )

        # 1. Explicit generation fence check before transport
        if expected_generation is not None:
            if type(expected_generation) is not int or expected_generation != entry.generation:
                raise PluginContractError(
                    "E_STALE_GENERATION",
                    f"Expected generation {expected_generation!r} does not match current generation {entry.generation}",
                )

        # 2. Explicit grant_id pre-transport revocation & generation check
        if grant_id is not None:
            if (
                self.gateway.revocation_fence.is_grant_revoked(grant_id)
                or grant_id in self.gateway.authority_adapter._retired_grant_ids
            ):
                raise PluginContractError("E_GRANT_REVOKED", f"Grant {grant_id!r} has been revoked")
            resolved_gid = self.gateway._promoted_grant_ids.get(grant_id, grant_id)
            if (
                self.gateway.revocation_fence.is_grant_revoked(resolved_gid)
                or resolved_gid in self.gateway.authority_adapter._retired_grant_ids
            ):
                raise PluginContractError("E_GRANT_REVOKED", f"Grant {grant_id!r} has been revoked")
            grant_obj = self.gateway._active_grants.get(resolved_gid)
            if grant_obj is not None:
                if grant_obj.revoked:
                    raise PluginContractError("E_GRANT_REVOKED", f"Grant {grant_id!r} has been revoked")
                if grant_obj.generation != entry.generation:
                    raise PluginContractError(
                        "E_STALE_GENERATION",
                        f"Grant {grant_id!r} generation {grant_obj.generation} is stale (current {entry.generation})",
                    )
                if grant_obj.host_identity != hi_ref:
                    g_hi = grant_obj.host_identity
                    if (g_hi.principal, g_hi.profile, g_hi.account, g_hi.task_scope) == (
                        hi_ref.principal,
                        hi_ref.profile,
                        hi_ref.account,
                        hi_ref.task_scope,
                    ):
                        raise PluginContractError("E_STALE_GENERATION", "Stale host identity generation for grant")
                    raise PluginContractError("E_GRANT_DENIED", "Grant belongs to a different host identity")

        # 3. Pre-transport plugin revocation / compatibility / enabled / readiness gates
        if self.gateway.revocation_fence.is_plugin_disabled(entry.plugin_id) or "revoked" in entry.projection_flags:
            raise PluginContractError("E_GRANT_REVOKED", f"Plugin {entry.plugin_id!r} is revoked or disabled")
        if not entry.compatible or "incompatible" in entry.projection_flags:
            raise PluginContractError("E_UNSUPPORTED", f"Plugin {entry.plugin_id!r} is incompatible with this host")
        if not entry.enabled:
            raise PluginContractError("E_GRANT_DENIED", f"Plugin {entry.plugin_id!r} is disabled")
        if entry.runtime_state != "ready" or not entry.probe_observed_at:
            raise PluginContractError(
                "E_HEALTH_FAILED",
                f"Plugin {entry.plugin_id!r} is {entry.runtime_state!r} and not ready; live probe required",
            )

        auth_inst = self.gateway.authority_adapter.get_installation(entry.installation_id)
        if auth_inst is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Plugin installation {entry.installation_id!r} not registered")
        if not auth_inst.enabled:
            raise PluginContractError(
                "E_GRANT_DENIED",
                f"Plugin {entry.plugin_id!r} requires explicit host re-authorization",
            )
        if auth_inst.generation != entry.generation:
            raise PluginContractError(
                "E_STALE_GENERATION",
                f"Plugin {entry.plugin_id!r} generation mismatch ({entry.generation} != {auth_inst.generation})",
            )
        if not entry.active_grant:
            raise PluginContractError("E_GRANT_DENIED", f"Plugin {entry.plugin_id!r} has no active grant")

        cap = self.gateway.inventory.get_capability(eff_provider, eff_server, eff_tool, plugin_id=entry.plugin_id)
        if cap is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Capability {eff_tool!r} is not currently callable")
        if cap.generation != entry.generation:
            raise PluginContractError("E_STALE_GENERATION", "Capability generation changed before dispatch")
        risk_tier = _tool_risk_tier(cap)
        if risk_tier == "E3":
            raise PluginContractError(
                "E_GRANT_DENIED", "E3 execution requires Mimi Payment Gateway and authenticated user takeover",
                details={"risk_tier": "E3", "reason": "payment_gateway_required"},
            )
        if risk_tier == "E2" and grant_id is None and grant_ref is None:
            # Pin the exact live host grant before entering the gateway's HostAuthority gate.
            grants, _ = self._active_grants_for_entry(entry, hi_ref, now_dt=datetime.now(timezone.utc))
            grant = grants.get(cap.raw_key())
            if grant is None:
                raise PluginContractError(
                    "E_GRANT_DENIED",
                    "E2 execution requires a live HostAuthority grant for this capability",
                )
            grant_id = grant.grant_id

        # Gateway rechecks HostAuthority, the pinned generation, and revocation before transport.
        capture = _CHAT_APP_CAPTURE.get() if (message_id is None and chat_app_receipt is None) else None
        sink = capture(self, hi_ref, session_id, run_id) if capture is not None else None
        captured = False

        def track(receipt):
            nonlocal captured
            if sink is not None:
                sink(receipt)
                captured = True

        invoked = self.gateway.invoke(
            identity,
            plugin_id=entry.plugin_id,
            raw_provider_id=eff_provider,
            raw_server_id=eff_server,
            raw_tool_name=eff_tool,
            arguments=arguments,
            grant_id=grant_id,
            grant_ref=grant_ref,
            expected_generation=entry.generation,
            session_id=session_id,
            run_id=run_id,
            deadline_ms=deadline_ms,
            request_id=request_id,
            raise_on_error=True,
            chat_message_id=message_id,
            chat_app_sink=track if sink is not None else None,
            chat_app_only=chat_app_only,
            chat_app_receipt=chat_app_receipt,
        )
        return {
            **invoked,
            **({"chat_app_captured": True} if chat_app_only and captured else {}),
            "tool_key": make_chat_tool_key(entry.plugin_id, eff_provider, eff_server, eff_tool),
        }

    def read_chat_app(
        self, identity: Any, *, receipt: str, session_id: str, run_id: str, message_id: str,
    ) -> dict[str, Any]:
        """Explicit host-only readback; no tool arguments, URI, or grant supplied by the caller."""
        return self.gateway.read_chat_app(
            identity, receipt=receipt, session_id=session_id, run_id=run_id, message_id=message_id,
        )
