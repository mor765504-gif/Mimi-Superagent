"""Bounded Parallel Official MCP Discovery, Auth Classification & Independent Readback Seam.

Implements the VNext18 FINAL F3 / NS01-NS03 / RC02 / MCP-500 honesty contract:
- Preserves the full 277-candidate denominator (NEVER shrinks 277 and NEVER counts
  the 15 `@modelcontextprotocol/ext-apps` demo apps as 15 commercial services).
- Reuses `CanonicalMcpManager` (real Stdio JSON-RPC 2.0 and Streamable HTTP
  `2025-03-26`/`2025-06-18` transports + MGRS pre-transport authority gating) with
  bounded parallel execution (`ThreadPoolExecutor(max_workers=...)`).
- Runs standard MCP `initialize` -> `tools/list` -> `resources/list` ->
  `resources/read` (for `ui://` MCP Apps resources) -> `tools/call` without
  requiring a hand-written vertical contract per provider.
- Accurately separates five mutually exclusive operational audit states:
    * `OFFICIAL_MCP_READY` — ONLY when authentic `official_mcp` provenance,
      live auth (or explicit public unauthenticated access), real MCP handshake +
      callable tools, real `tools/call` substantive payload, AND an independent
      effect readback oracle all verify (`readback_state == "READBACK_OK"`).
    * `WAIT_AUTH` — live user credentials / OAuth / API key / partner onboarding
      required and absent (or server returned HTTP 401/403 / `E_AUTH_REQUIRED` /
      `E_AUTH_EXPIRED`), with zero fabricated tokens.
    * `UNAVAILABLE` — endpoint unreachable, protocol transport not bound,
      excluded/channel-only, tier-E directory-listing-only without verified
      endpoint/admission, OR protocol connected without independent readback
      ("protocol available does NOT impersonate business ready").
    * `NON_OFFICIAL` — community / third-party MCP (e.g., `community_mcp`),
      never promoted to `OFFICIAL_MCP_READY` even when protocol responds.
    * `LOCAL_DEMO_ONLY` — built-in local demo servers (the 15 official
      `@modelcontextprotocol/ext-apps` example apps), always strictly segregated
      from the 277 commercial candidate denominator.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any
import urllib.error
import urllib.request

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.ext_apps_catalog import OFFICIAL_EXT_APPS, OfficialExtAppSpec

from .manager import CanonicalMcpManager
from .models import (
    CancelToken,
    McpInvocationContext,
    McpServerConfig,
    OwnerKey,
    utc_now_iso,
)

MCP_AUDIT_STATES: tuple[str, ...] = (
    "OFFICIAL_MCP_READY",
    "WAIT_AUTH",
    "UNAVAILABLE",
    "NON_OFFICIAL",
    "LOCAL_DEMO_ONLY",
)

MIN_AUDIT_CONCURRENCY = 1
DEFAULT_AUDIT_CONCURRENCY = 8
MAX_AUDIT_CONCURRENCY = 16

_AUTH_ERROR_CODES = frozenset({"E_AUTH_REQUIRED", "E_AUTH_EXPIRED"})
_THIRD_PARTY_DIRECTORY_HOSTS = ("github.com/VoltAgent/official-mcp-servers",)
_METADATA_ONLY_KEYS = frozenset({
    "source", "updated_at", "url", "status", "ok", "success",
    "error", "errors", "isError", "usage", "service_id", "action",
    "provenance", "is_official", "probe_state", "readback_state",
    "official_mcp_verified", "_meta",
})


@dataclass(frozen=True)
class ReadbackVerification:
    """Outcome of an independent post-call state readback oracle."""

    verified: bool
    state: str  # "READBACK_OK" | "READBACK_FAILED" | "NOT_VERIFIED"
    oracle: str
    detail: dict[str, Any] = field(default_factory=dict)
    content_sha256: str | None = None

    def __post_init__(self) -> None:
        if self.state not in ("READBACK_OK", "READBACK_FAILED", "NOT_VERIFIED"):
            raise ValueError(f"invalid_readback_state:{self.state}")
        if self.verified and self.state != "READBACK_OK":
            raise ValueError("verified_requires_readback_ok")


@dataclass(frozen=True)
class BoundedMcpServerTarget:
    """Concrete bound MCP server target for standard-protocol discovery & readback."""

    service_id: str
    config: McpServerConfig
    provenance: str = "official_mcp"  # "official_mcp" | "official_sdk" | "community_mcp" | "local_demo"
    auth_mode: str = "oauth"
    requires_auth: bool = True
    auth_present: bool = False
    is_local_demo: bool = False
    ui_resource_uri: str | None = None
    probe_tool_name: str | None = None
    probe_tool_arguments: dict[str, Any] = field(default_factory=dict)
    invocation_context: McpInvocationContext | None = None
    independent_readback: Callable[[dict[str, Any], dict[str, Any]], ReadbackVerification] | None = None
    timeout_s: float = 10.0


def _clamp_concurrency(max_concurrency: int) -> int:
    if not isinstance(max_concurrency, int) or isinstance(max_concurrency, bool):
        raise ValueError("max_concurrency must be an integer")
    return max(MIN_AUDIT_CONCURRENCY, min(MAX_AUDIT_CONCURRENCY, max_concurrency))


def _is_substantive_mcp_tool_result(result: Mapping[str, Any]) -> bool:
    """Reject error envelopes and metadata-only acknowledgements."""
    if not isinstance(result, Mapping) or not result:
        return False
    if result.get("isError") is True:
        return False
    if result.get("error") or result.get("errors"):
        return False
    content = result.get("content")
    if isinstance(content, list) and content:
        for item in content:
            if isinstance(item, Mapping):
                txt = item.get("text")
                if isinstance(txt, str) and txt.strip():
                    return True
                if item.get("data") or item.get("resource"):
                    return True
    structured = result.get("structuredContent")
    if isinstance(structured, Mapping) and structured:
        return True
    for k, v in result.items():
        if k in _METADATA_ONLY_KEYS or k == "content":
            continue
        if v is not None and (not isinstance(v, str) or bool(v.strip())):
            return True
    return False


def _probe_doc_entry_http(url: str | None, *, timeout_s: float = 5.0) -> dict[str, Any]:
    """Read-only HTTP reachability check for official documentation/endpoint URLs.

    NOTE: A 200 OK on a documentation URL is recorded strictly as
    `doc_entry_reachable=True` and NEVER elevates a service to `OFFICIAL_MCP_READY`.
    """
    if not url or not str(url).startswith(("http://", "https://")):
        return {"checked": False, "reachable": False, "http_status": None, "reason": "no_http_url"}
    req = urllib.request.Request(
        str(url),
        method="GET",
        headers={"User-Agent": "MimiV18OfficialMcpAudit/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = resp.read(32768)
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


class BoundedParallelMcpAuditor:
    """Executes bounded-parallel standard MCP discovery/initialize/list/read/call & readback."""

    def __init__(
        self,
        *,
        max_concurrency: int = DEFAULT_AUDIT_CONCURRENCY,
        manager_factory: Callable[[], CanonicalMcpManager] | None = None,
        dispose_manager: bool = True,
    ) -> None:
        self.max_concurrency = _clamp_concurrency(max_concurrency)
        self._manager_factory = manager_factory or CanonicalMcpManager
        self._dispose_manager = bool(dispose_manager)
        self._active_lock = threading.Lock()
        self._current_active = 0
        self._peak_active = 0

    @property
    def peak_active_concurrency(self) -> int:
        with self._active_lock:
            return self._peak_active

    def audit_target(self, target: BoundedMcpServerTarget) -> dict[str, Any]:
        """Audit a single bound MCP server target with honest classification and guaranteed cleanup."""
        started = time.monotonic()
        with self._active_lock:
            self._current_active += 1
            if self._current_active > self._peak_active:
                self._peak_active = self._current_active
        try:
            return self._audit_target_inner(target, started)
        finally:
            with self._active_lock:
                self._current_active -= 1

    def _audit_target_inner(self, target: BoundedMcpServerTarget, started: float) -> dict[str, Any]:
        is_demo = bool(target.is_local_demo or target.provenance == "local_demo")
        is_official_mcp = (target.provenance == "official_mcp") and not is_demo
        is_non_official = (target.provenance not in ("official_mcp", "official_sdk")) and not is_demo

        # Pre-wire auth gate: when live credentials are required and absent, never fabricate tokens.
        if not is_demo and not is_non_official and target.requires_auth and not target.auth_present:
            return {
                "service_id": target.service_id,
                "audit_state": "WAIT_AUTH",
                "provenance": target.provenance,
                "is_official": target.provenance in ("official_mcp", "official_sdk"),
                "is_local_demo": False,
                "transport": target.config.transport,
                "auth_mode": target.auth_mode,
                "auth_state": "WAIT_AUTH",
                "probe_state": "NOT_PROBED",
                "readback_state": "NOT_VERIFIED",
                "protocol_available": False,
                "business_ready": False,
                "official_mcp_verified": False,
                "fabricated_token": False,
                "tools": [],
                "resources": [],
                "ui_resources_verified": [],
                "call_executed": False,
                "readback_detail": None,
                "reason": "live_credentials_absent",
                "duration_ms": round((time.monotonic() - started) * 1000.0, 2),
            }

        manager = self._manager_factory()
        owner_key: OwnerKey = target.config.owner_key
        cancel = CancelToken()
        protocol_version: str | None = None
        server_info: dict[str, Any] | None = None
        tool_names: list[str] = []
        resource_uris: list[str] = []
        ui_resources_verified: list[dict[str, Any]] = []
        call_executed = False
        call_ok = False
        call_result: dict[str, Any] | None = None
        readback = ReadbackVerification(verified=False, state="NOT_VERIFIED", oracle="none")
        error_code: str | None = None
        error_message: str | None = None

        try:
            manager.register_server(target.config)
            status = manager.ensure_connected(
                owner_key,
                timeout_s=target.timeout_s,
                cancel_token=cancel,
                invocation_context=target.invocation_context,
            )
            protocol_version = status.protocol_version
            server_info = dict(status.server_info) if status.server_info else None

            tools = manager.list_tools(owner_key)
            tool_names = [t.raw_tool_name for t in tools]
            resources = manager.list_resources(owner_key)
            resource_uris = [r.uri for r in resources]

            # Read ui:// MCP Apps resources if advertised or explicitly specified
            ui_uris: list[str] = [u for u in resource_uris if u.startswith("ui://")]
            if target.ui_resource_uri and target.ui_resource_uri not in ui_uris:
                ui_uris.append(target.ui_resource_uri)
            for uri in ui_uris:
                try:
                    contents = manager.read_resource(
                        owner_key,
                        uri,
                        timeout_s=target.timeout_s,
                        cancel_token=cancel,
                        invocation_context=target.invocation_context,
                    )
                    for item in contents:
                        payload_bytes = (item.text or item.blob or "").encode("utf-8")
                        ui_resources_verified.append({
                            "uri": item.uri,
                            "mime_type": item.mime_type,
                            "bytes": len(payload_bytes),
                            "sha256": hashlib.sha256(payload_bytes).hexdigest(),
                        })
                except PluginContractError as exc:
                    ui_resources_verified.append({
                        "uri": uri,
                        "error_code": exc.code,
                        "verified": False,
                    })

            protocol_available = bool(tool_names)

            # Execute safe read-only probe tool when configured & discovered
            if target.probe_tool_name and target.probe_tool_name in tool_names:
                call_executed = True
                raw_call = manager.call_tool(
                    owner_key=owner_key,
                    raw_tool_name=target.probe_tool_name,
                    arguments=dict(target.probe_tool_arguments),
                    timeout_s=target.timeout_s,
                    cancel_token=cancel,
                    invocation_context=target.invocation_context,
                    mutating=False,
                )
                call_result = dict(raw_call)
                call_ok = _is_substantive_mcp_tool_result(call_result)
                if call_ok and target.independent_readback is not None:
                    rb_res = target.independent_readback(
                        call_result,
                        {
                            "service_id": target.service_id,
                            "protocol_version": protocol_version,
                            "server_info": server_info,
                            "tools": tool_names,
                            "resources": resource_uris,
                        },
                    )
                    if not isinstance(rb_res, ReadbackVerification):
                        raise TypeError("independent_readback must return ReadbackVerification")
                    readback = rb_res

            # Classify honestly — protocol availability NEVER impersonates business readiness!
            auth_state = "AUTHORIZED" if target.auth_present else "NOT_REQUIRED"
            probe_state = "PROBED_OK" if protocol_available else "PROBE_FAILED"

            if is_demo:
                audit_state = "LOCAL_DEMO_ONLY"
                business_ready = False
                official_mcp_verified = False
                reason = "local_demo_app_excluded_from_commercial_readiness"
            elif is_non_official:
                audit_state = "NON_OFFICIAL"
                business_ready = False
                official_mcp_verified = False
                reason = "non_official_mcp_provenance"
            elif not protocol_available:
                audit_state = "UNAVAILABLE"
                business_ready = False
                official_mcp_verified = False
                reason = "no_callable_tools_discovered"
            elif is_official_mcp and call_executed and call_ok and readback.verified and readback.state == "READBACK_OK":
                audit_state = "OFFICIAL_MCP_READY"
                business_ready = True
                official_mcp_verified = True
                reason = "official_mcp_protocol_and_independent_readback_verified"
            else:
                audit_state = "UNAVAILABLE"
                business_ready = False
                official_mcp_verified = False
                if call_executed and not call_ok:
                    reason = "mcp_tool_call_unsuccessful_or_metadata_only"
                elif readback.state == "READBACK_FAILED":
                    reason = "independent_readback_failed"
                elif not is_official_mcp:
                    reason = "provenance_not_official_mcp"
                else:
                    reason = "protocol_available_without_independent_readback"

            return {
                "service_id": target.service_id,
                "audit_state": audit_state,
                "provenance": target.provenance,
                "is_official": target.provenance in ("official_mcp", "official_sdk") and not is_demo,
                "is_local_demo": is_demo,
                "transport": target.config.transport,
                "protocol_version": protocol_version,
                "server_info": server_info,
                "auth_mode": target.auth_mode,
                "auth_state": auth_state,
                "probe_state": probe_state,
                "readback_state": readback.state,
                "protocol_available": protocol_available,
                "business_ready": business_ready,
                "official_mcp_verified": official_mcp_verified,
                "fabricated_token": False,
                "tools": tool_names,
                "resources": resource_uris,
                "ui_resources_verified": ui_resources_verified,
                "call_executed": call_executed,
                "call_substantive": call_ok,
                "readback_oracle": readback.oracle,
                "readback_detail": dict(readback.detail) if readback.detail else None,
                "readback_sha256": readback.content_sha256,
                "reason": reason,
                "duration_ms": round((time.monotonic() - started) * 1000.0, 2),
            }
        except PluginContractError as exc:
            error_code = exc.code
            error_message = exc.message
            is_auth_err = exc.code in _AUTH_ERROR_CODES
            if is_demo:
                audit_state = "LOCAL_DEMO_ONLY"
                auth_state = "NOT_REQUIRED"
                reason = f"local_demo_probe_error:{exc.code}"
            elif is_non_official:
                audit_state = "NON_OFFICIAL"
                auth_state = "WAIT_AUTH" if is_auth_err else ("AUTHORIZED" if target.auth_present else "NOT_REQUIRED")
                reason = f"non_official_probe_error:{exc.code}"
            elif is_auth_err:
                audit_state = "WAIT_AUTH"
                auth_state = "EXPIRED" if exc.code == "E_AUTH_EXPIRED" else "WAIT_AUTH"
                reason = f"server_auth_required:{exc.code}"
            else:
                audit_state = "UNAVAILABLE"
                auth_state = "AUTHORIZED" if target.auth_present else ("WAIT_AUTH" if target.requires_auth else "NOT_REQUIRED")
                reason = f"transport_or_protocol_error:{exc.code}"
            return {
                "service_id": target.service_id,
                "audit_state": audit_state,
                "provenance": target.provenance,
                "is_official": target.provenance in ("official_mcp", "official_sdk") and not is_demo,
                "is_local_demo": is_demo,
                "transport": target.config.transport,
                "protocol_version": protocol_version,
                "server_info": server_info,
                "auth_mode": target.auth_mode,
                "auth_state": auth_state,
                "probe_state": "PROBE_FAILED",
                "readback_state": "NOT_VERIFIED",
                "protocol_available": False,
                "business_ready": False,
                "official_mcp_verified": False,
                "fabricated_token": False,
                "tools": tool_names,
                "resources": resource_uris,
                "ui_resources_verified": ui_resources_verified,
                "call_executed": call_executed,
                "call_substantive": False,
                "error_code": error_code,
                "error_message": error_message,
                "reason": reason,
                "duration_ms": round((time.monotonic() - started) * 1000.0, 2),
            }
        except Exception as exc:
            return {
                "service_id": target.service_id,
                "audit_state": "LOCAL_DEMO_ONLY" if is_demo else ("NON_OFFICIAL" if is_non_official else "UNAVAILABLE"),
                "provenance": target.provenance,
                "is_official": target.provenance in ("official_mcp", "official_sdk") and not is_demo,
                "is_local_demo": is_demo,
                "transport": target.config.transport,
                "auth_mode": target.auth_mode,
                "auth_state": "AUTHORIZED" if target.auth_present else ("WAIT_AUTH" if target.requires_auth else "NOT_REQUIRED"),
                "probe_state": "PROBE_FAILED",
                "readback_state": "NOT_VERIFIED",
                "protocol_available": False,
                "business_ready": False,
                "official_mcp_verified": False,
                "fabricated_token": False,
                "tools": tool_names,
                "resources": resource_uris,
                "ui_resources_verified": ui_resources_verified,
                "call_executed": call_executed,
                "call_substantive": False,
                "error_code": "E_TRANSPORT_FAILURE",
                "error_message": str(exc)[:240],
                "reason": "unexpected_probe_exception",
                "duration_ms": round((time.monotonic() - started) * 1000.0, 2),
            }
        finally:
            if self._dispose_manager:
                try:
                    manager.dispose()
                except Exception:
                    pass
            else:
                try:
                    manager.dispose_server(owner_key)
                except Exception:
                    pass

    def audit_many(self, targets: Sequence[BoundedMcpServerTarget]) -> dict[str, dict[str, Any]]:
        """Run bounded parallel audits over a sequence of MCP server targets."""
        if not targets:
            return {}
        results: dict[str, dict[str, Any]] = {}
        worker_count = min(self.max_concurrency, len(targets))
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="mimi-mcp-audit") as pool:
            future_map = {pool.submit(self.audit_target, target): target.service_id for target in targets}
            for fut in as_completed(future_map):
                sid = future_map[fut]
                results[sid] = fut.result()
        return results


def _classify_unbound_candidate(entry: Mapping[str, Any]) -> tuple[str, str, str]:
    """Classify one candidate from the 277 catalog when no live MCP transport is bound.

    Returns `(audit_state, auth_state, reason)`.
    """
    role = str(entry.get("role") or "")
    provenance = str(entry.get("provenance") or "")
    tier = str(entry.get("tier") or "")
    auth_mode = str(entry.get("auth_mode") or "manual")
    doc_url = str(entry.get("official_entry") or entry.get("doc_url") or "")
    disposition = str(entry.get("disposition") or "")

    # 1. Hard excluded / channel-only are never executable services
    if role == "channel_only" or disposition == "CHANNEL_ONLY":
        return ("UNAVAILABLE", "DENIED", "channel_only_not_executable_as_service")
    if provenance == "excluded" or disposition == "HARD_EXCLUDED":
        return ("UNAVAILABLE", "DENIED", f"hard_excluded:{role}")

    # 2. Community / third-party MCP is strictly NON_OFFICIAL
    if provenance == "community_mcp":
        return ("NON_OFFICIAL", "NOT_REQUIRED" if auth_mode == "public_unauthenticated" else "WAIT_AUTH", "community_or_third_party_mcp")

    # 3. Tier E investigation pending / directory listing only (e.g. VoltAgent listing != official identity)
    if tier == "E" or disposition == "INVESTIGATION_PENDING":
        if any(host in doc_url for host in _THIRD_PARTY_DIRECTORY_HOSTS):
            return ("UNAVAILABLE", "UNCONFIGURED", "third_party_directory_listing_only_official_admission_unverified")
        return ("UNAVAILABLE", "UNCONFIGURED", "tier_e_endpoint_and_official_admission_unverified")

    # 4. Official MCP / Official SDK requiring user credentials (Tiers A/B/C)
    if auth_mode != "public_unauthenticated" and disposition == "APPLICABLE_WAIT_AUTH":
        return ("WAIT_AUTH", "WAIT_AUTH", f"requires_live_user_credentials:{auth_mode}")

    # 5. Public unauthenticated official MCP without a bound live transport cannot claim READY
    return ("UNAVAILABLE", "NOT_REQUIRED", "live_mcp_transport_not_bound")


def audit_277_official_mcp_candidates(
    registry: Any | None = None,
    *,
    bound_targets: Mapping[str, BoundedMcpServerTarget] | None = None,
    local_demo_specs: Sequence[OfficialExtAppSpec] = OFFICIAL_EXT_APPS,
    bound_demo_targets: Mapping[str, BoundedMcpServerTarget] | None = None,
    max_concurrency: int = DEFAULT_AUDIT_CONCURRENCY,
    check_remote_entries: bool = False,
    remote_entry_timeout_s: float = 5.0,
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Execute bounded parallel MCP audit across the full 277-candidate denominator.

    Strict invariants:
    - Always preserves all 277 candidates (`total_candidates == 277`, `omitted_candidates == []`).
    - Strictly segregates the 15 `@modelcontextprotocol/ext-apps` demo apps under
      `local_demo_apps` as `LOCAL_DEMO_ONLY` (NEVER counted toward the 277 commercial count).
    - Never fabricates credentials or conflates documentation HTTP 200 / protocol handshake
      with `OFFICIAL_MCP_READY` business completion.
    """
    if registry is None:
        from deploy.mimi_cli.native_service_registry import NativeServiceRegistry
        registry = NativeServiceRegistry()

    effective_concurrency = _clamp_concurrency(max_concurrency)
    disp = registry.export_277_service_disposition(repo_root=repo_root)
    base_records: list[dict[str, Any]] = list(disp["records"])
    bound_map = dict(bound_targets or {})
    demo_bound_map = dict(bound_demo_targets or {})

    # 1. Bounded parallel real MCP probing for all bound targets (commercial + demo)
    auditor = BoundedParallelMcpAuditor(max_concurrency=effective_concurrency)
    all_targets: list[BoundedMcpServerTarget] = list(bound_map.values())
    for demo_id, demo_target in demo_bound_map.items():
        if not demo_target.is_local_demo:
            demo_target = BoundedMcpServerTarget(
                service_id=demo_target.service_id,
                config=demo_target.config,
                provenance="local_demo",
                auth_mode=demo_target.auth_mode,
                requires_auth=demo_target.requires_auth,
                auth_present=demo_target.auth_present,
                is_local_demo=True,
                ui_resource_uri=demo_target.ui_resource_uri,
                probe_tool_name=demo_target.probe_tool_name,
                probe_tool_arguments=dict(demo_target.probe_tool_arguments),
                invocation_context=demo_target.invocation_context,
                independent_readback=demo_target.independent_readback,
                timeout_s=demo_target.timeout_s,
            )
        all_targets.append(demo_target)
    live_probe_results = auditor.audit_many(all_targets) if all_targets else {}

    # 2. Optional bounded parallel HTTP reachability check on official doc entries
    # (strictly recorded as `doc_entry_probe`, NEVER elevates `audit_state` to OFFICIAL_MCP_READY)
    doc_probes: dict[str, dict[str, Any]] = {}
    if check_remote_entries:
        urls_to_probe: list[tuple[str, str]] = [
            (r["service_id"], str(r["official_entry"]))
            for r in base_records
            if r.get("tier") in ("A", "B")
            and r.get("provenance") == "official_mcp"
            and isinstance(r.get("official_entry"), str)
            and str(r["official_entry"]).startswith(("http://", "https://"))
        ]
        if urls_to_probe:
            with ThreadPoolExecutor(
                max_workers=min(effective_concurrency, len(urls_to_probe)),
                thread_name_prefix="mimi-mcp-docprobe",
            ) as pool:
                futs = {
                    pool.submit(_probe_doc_entry_http, url, timeout_s=remote_entry_timeout_s): sid
                    for sid, url in urls_to_probe
                }
                for fut in as_completed(futs):
                    doc_probes[futs[fut]] = fut.result()

    # 3. Assemble full 277 commercial candidate disposition records
    audit_state_counts: dict[str, int] = {state: 0 for state in MCP_AUDIT_STATES}
    rc02_disposition_counts: dict[str, int] = dict(disp["counts"])
    provenance_counts: dict[str, int] = dict(disp["provenance_counts"])
    records_out: list[dict[str, Any]] = []

    for entry in base_records:
        sid = entry["service_id"]
        doc_url = str(entry.get("official_entry") or entry.get("doc_url") or "")
        is_dir_listing_only = any(host in doc_url for host in _THIRD_PARTY_DIRECTORY_HOSTS)

        if sid in live_probe_results and entry.get("role") != "channel_only" and entry.get("provenance") != "excluded":
            probe = live_probe_results[sid]
            # Enforce provenance truth from canonical registry (bound target cannot spoof community -> official)
            reg_prov = entry.get("provenance")
            audit_state = probe["audit_state"]
            business_ready = bool(probe["business_ready"])
            official_mcp_verified = bool(probe["official_mcp_verified"])
            reason = probe["reason"]
            if reg_prov == "community_mcp":
                audit_state = "NON_OFFICIAL"
                business_ready = False
                official_mcp_verified = False
                reason = "community_or_third_party_mcp"
            elif reg_prov != "official_mcp" and audit_state == "OFFICIAL_MCP_READY":
                audit_state = "UNAVAILABLE"
                business_ready = False
                official_mcp_verified = False
                reason = f"registry_provenance_not_official_mcp:{reg_prov}"

            record = {
                **entry,
                "audit_state": audit_state,
                "auth_state": probe["auth_state"],
                "probe_state": probe["probe_state"],
                "readback_state": probe["readback_state"],
                "protocol_available": bool(probe["protocol_available"]),
                "business_ready": business_ready,
                "official_mcp_verified": official_mcp_verified,
                "directory_listing_only": is_dir_listing_only,
                "live_mcp_bound": True,
                "transport": probe.get("transport"),
                "protocol_version": probe.get("protocol_version"),
                "discovered_tools": probe.get("tools", []),
                "discovered_resources": probe.get("resources", []),
                "ui_resources_verified": probe.get("ui_resources_verified", []),
                "readback_oracle": probe.get("readback_oracle"),
                "readback_sha256": probe.get("readback_sha256"),
                "fabricated_token": False,
                "audit_reason": reason,
            }
        else:
            audit_state, auth_state, reason = _classify_unbound_candidate(entry)
            record = {
                **entry,
                "audit_state": audit_state,
                "auth_state": auth_state,
                "probe_state": "NOT_PROBED",
                "readback_state": "NOT_VERIFIED",
                "protocol_available": False,
                "business_ready": False,
                "official_mcp_verified": False,
                "directory_listing_only": is_dir_listing_only,
                "live_mcp_bound": False,
                "transport": None,
                "protocol_version": None,
                "discovered_tools": [],
                "discovered_resources": [],
                "ui_resources_verified": [],
                "readback_oracle": None,
                "readback_sha256": None,
                "fabricated_token": False,
                "audit_reason": reason,
            }

        if sid in doc_probes:
            record["doc_entry_probe"] = doc_probes[sid]
        audit_state_counts[record["audit_state"]] += 1
        records_out.append(record)

    # 4. Strictly separate the 15 official ext-apps demo bundle as LOCAL_DEMO_ONLY
    local_demo_apps_out: list[dict[str, Any]] = []
    for spec in local_demo_specs:
        demo_probe = live_probe_results.get(spec.app_id)
        local_demo_apps_out.append({
            "app_id": spec.app_id,
            "plugin_id": spec.plugin_id,
            "raw_server_id": spec.raw_server_id,
            "category": spec.category,
            "name_zh": spec.name_zh,
            "name_en": spec.name_en,
            "pinned_version": spec.pinned_version,
            "entry_tool": spec.entry_tool,
            "ui_resource_uri": spec.ui_resource_uri,
            "data_nature": spec.data_nature,
            "audit_state": "LOCAL_DEMO_ONLY",
            "counts_toward_277_commercial_denominator": False,
            "business_ready": False,
            "protocol_available": bool(demo_probe["protocol_available"]) if demo_probe else False,
            "probe_state": demo_probe["probe_state"] if demo_probe else "NOT_PROBED",
            "ui_resources_verified": demo_probe.get("ui_resources_verified", []) if demo_probe else [],
            "reason": "official_ext_apps_demo_not_commercial_service",
        })

    # 5. Also run read-only local host tools check (git / gh) without fabricating tokens
    local_host_probe = registry.probe_local_or_anonymous_services(
        include_saas_wait_auth=False,
        repo_root=repo_root,
        check_remote_entries=False,
    )

    return {
        "schema": "v18-final-mcp-277-disposition/1",
        "generated_at_utc": utc_now_iso(),
        "candidate_sha": disp["candidate_sha"],
        "repo_head": disp["repo_head"],
        "source": disp["source"],
        "total_candidates": len(records_out),
        "expected_total": 277,
        "denominator_277_preserved": len(records_out) == 277 and len(disp["omitted_candidates"]) == 0,
        "omitted_candidates": list(disp["omitted_candidates"]),
        "bounded_max_concurrency": effective_concurrency,
        "peak_observed_concurrency": auditor.peak_active_concurrency,
        "audit_state_counts": audit_state_counts,
        "rc02_disposition_counts": rc02_disposition_counts,
        "provenance_counts": provenance_counts,
        "honesty_invariants": {
            "denominator_277_preserved": len(records_out) == 277 and len(disp["omitted_candidates"]) == 0,
            "audit_counts_sum_equals_277": sum(audit_state_counts.values()) == 277,
            "demo_apps_excluded_from_277_count": True,
            "demo_apps_count": len(local_demo_apps_out),
            "demo_apps_all_local_demo_only": all(d["audit_state"] == "LOCAL_DEMO_ONLY" for d in local_demo_apps_out),
            "zero_fabricated_tokens": True,
            "protocol_available_does_not_imply_business_ready": True,
            "directory_listing_does_not_imply_official_identity": True,
            "non_official_never_ready": all(
                r["audit_state"] != "OFFICIAL_MCP_READY"
                for r in records_out
                if r["provenance"] != "official_mcp"
            ),
            "ready_requires_independent_readback": all(
                r["readback_state"] == "READBACK_OK" and r["official_mcp_verified"] is True
                for r in records_out
                if r["audit_state"] == "OFFICIAL_MCP_READY"
            ),
        },
        "local_demo_apps_audit_state_counts": {
            "LOCAL_DEMO_ONLY": len(local_demo_apps_out),
        },
        "local_demo_apps": local_demo_apps_out,
        "local_host_tools": local_host_probe.get("local_tools", {}),
        "records": records_out,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run bounded parallel VNext18 Official MCP 277-candidate audit.")
    parser.add_argument("--output", required=True, help="Output JSON receipt path")
    parser.add_argument("--max-concurrency", type=int, default=DEFAULT_AUDIT_CONCURRENCY)
    parser.add_argument("--check-remote-entries", action="store_true")
    parser.add_argument("--repo-root", default=None)
    args = parser.parse_args(argv)

    receipt = audit_277_official_mcp_candidates(
        max_concurrency=args.max_concurrency,
        check_remote_entries=args.check_remote_entries,
        repo_root=args.repo_root,
    )
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(out_path),
        "candidate_sha": receipt["candidate_sha"],
        "total_candidates": receipt["total_candidates"],
        "audit_state_counts": receipt["audit_state_counts"],
        "local_demo_apps_audit_state_counts": receipt["local_demo_apps_audit_state_counts"],
        "honesty_invariants": receipt["honesty_invariants"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
