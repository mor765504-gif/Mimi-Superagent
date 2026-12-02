"""UI26 browser boundary for Unified Plugin Gateway (`/api/features/plugins/*`, V17P-W06).

Mounts directly into `frontend/server/app.py` (`App`), enforces fail-closed host
authentication (`401 AUTHENTICATION_REQUIRED`), delegates exclusively to
`app.services.get('plugin_gateway')`, and maps sanitized W02 `PluginContractError`
codes onto HTTP `ApiError` responses without leaking credentials or stack traces.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPSConnection
import ipaddress
import json
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory
from threading import RLock
from time import monotonic
from typing import Any
from urllib.parse import urlencode, urlsplit

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.gateway import (
    normalize_credential_ref_config,
    resolve_credential_ref_id,
)
from adapters.plugin_gateway.market_client import (
    MarketClientError,
    MarketCompatibilityError,
    MarketNotFoundError,
    MarketUrlError,
    MarketValidationError,
)
from adapters.plugin_gateway.security.credential_broker import OAuthClientConfig
from adapters.plugin_gateway.security.vault import MacOSKeychainBackend, MimiVault

from ..connections.feature import (
    CAPABILITY_REGIONS, capability_registry, mcp_endpoint, region_availability, registry_state,
)


_MANAGED_PREFIX = "capability.mcp."
_OAUTH_RETURN = "/api/features/auth/callback"
_AUTH_ERRORS = {"E_AUTH_REQUIRED", "E_AUTH_EXPIRED", "E_GRANT_REVOKED"}
_BEARER = re.compile(r"[A-Za-z0-9._~+/=-]{4,8192}")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_AUTH_MODES = {"public_unauthenticated", "api_key", "oauth"}
_SHOP_READ_TOOLS = frozenset({
    "search_catalog", "lookup_catalog", "get_product", "search_locations", "lookup_locations",
})


def _endpoint(value, *, allow_loopback=False):
    if not isinstance(value, str) or len(value) > 2048 or not value.isascii() or any(
        ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in value
    ):
        raise PluginContractError("E_BAD_MANIFEST", "Invalid MCP or OAuth endpoint")
    try:
        parsed = urlsplit(value)
        parsed.port
        if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or "?" in value or "#" in value):
            raise ValueError
        if allow_loopback and parsed.scheme == "http" and parsed.hostname in _LOOPBACK:
            return value
        if parsed.scheme != "https" or parsed.hostname in _LOOPBACK:
            raise ValueError
        try:
            address = ipaddress.ip_address(parsed.hostname)
        except ValueError:
            if "." not in parsed.hostname or parsed.hostname.endswith((".local", ".localhost")):
                raise ValueError from None
        else:
            if not address.is_global or address.is_multicast:
                raise ValueError
    except ValueError:
        raise PluginContractError("E_BAD_MANIFEST", "Use an HTTPS endpoint without embedded credentials") from None
    return value


def _oauth_token_post(request, timeout, resource):
    """Send a resource-bound token exchange with TLS and no redirects or proxies."""
    url = urlsplit(request.full_url)
    conn = HTTPSConnection(url.hostname, url.port or 443, timeout=timeout)
    try:
        conn.request("POST", url.path or "/", request.data + b"&" + urlencode(
            {"resource": resource}
        ).encode(), headers=dict(request.header_items()))
        response = conn.getresponse()
        return response.status, {}, response.read(65537)
    finally:
        conn.close()


class CapabilityMcp:
    """Capability Center lifecycle on the host's existing gateway and installation store."""

    def __init__(self, app, gateway):
        self.app = app
        self.gateway = gateway
        self.broker = gateway.credential_broker
        self._lock = RLock()
        self._pending = {}

    def _vault(self):
        with self._lock:
            vault = self.broker._vault or self.app.services.get("mimi_vault")
            if vault is None:
                if sys.platform != "darwin":
                    raise PluginContractError("E_UNSUPPORTED", "Host credential vault unavailable")
                vault = MimiVault(
                    backend=MacOSKeychainBackend(use_keyring=False),
                    persistence_path=self.gateway.store.layout.plugins_root / "capability-vault.json",
                    revocation_fence=self.gateway.revocation_fence,
                )
            if vault.revocation_fence is not self.gateway.revocation_fence:
                raise PluginContractError("E_UNSUPPORTED", "Host credential vault fence mismatch")
            if self.broker._vault is not vault:
                self.broker.attach_vault(vault)
            return vault

    def can_configure_local(self, request):
        if request.remote_addr not in _LOOPBACK:
            return False
        if not self.app.remote_config.enabled:
            return True
        origin = urlsplit("https://" + request.headers.get("Host", ""))
        return origin.hostname in _LOOPBACK and self.app._extract_remote_token(request.headers) is None

    @staticmethod
    def _plugin_id(host, service_id):
        scope = json.dumps((host.principal, host.profile, host.account, host.task_scope, service_id))
        return _MANAGED_PREFIX + sha256(scope.encode()).hexdigest()[:32]

    @staticmethod
    def _binding_id(pid, lease_id):
        # Storage consent survives a runtime Disable. Invocation authority is
        # still fenced on the actual installation and each tool grant.
        return f"storage-{pid}-{lease_id}"

    def _credential_headers(self, host, pid, cfg):
        vault = self._vault()
        handle = cfg["credential_handle"]
        binding = self._binding_id(pid, cfg["credential_lease"])
        url = urlsplit(cfg["url"])

        def authorization(payload):
            token = json.loads(payload)["access_token"]
            with self.broker._lock:
                self.broker._remember_secret_locked(token)
            return {"Authorization": f"Bearer {token}"}

        return vault.use_secret(
            handle, principal=host.principal, profile=host.profile, account=host.account,
            host_generation=host.generation, origin=f"{url.scheme}://{url.netloc}",
            scope="credential.use", grant_id=binding, grant_generation=1, consumer=authorization,
        )

    def _store_credential(self, host, pid, cfg, secret, ttl):
        self._vault()
        url = urlsplit(cfg["url"])
        lease_id = secrets.token_hex(16)
        binding = self._binding_id(pid, lease_id)
        stored = self.broker.store_vault_credential(
            host_identity=host, installation_id=binding, plugin_id=binding, grant_id=binding,
            generation=1, origin=f"{url.scheme}://{url.netloc}", access_token=secret, ttl_seconds=ttl,
        )
        return {**cfg, "credential_handle": stored.handle, "credential_lease": lease_id}

    def _retire_credential(self, cfg):
        if cfg.get("credential_handle"):
            self._vault()
            self.broker.revoke_credential(cfg["credential_handle"])

    def _projection(self, host, pid, cfg, status):
        auth_mode = cfg["capability_auth"]
        configured = not cfg.get("capability_disconnected")
        failure = cfg.get("capability_error")
        if not configured:
            state, reason = "NOT_CONNECTED", None
        elif cfg.get("capability_disabled"):
            state, reason = "DISABLED", None
        elif auth_mode != "public_unauthenticated" and not cfg.get("credential_handle"):
            state, reason = "WAIT_AUTH", failure or "credential_required"
        else:
            try:
                if cfg.get("credential_handle"):
                    meta = self._vault().get_metadata(
                        cfg["credential_handle"], principal=host.principal,
                        profile=host.profile, account=host.account,
                    )
                    if meta.status != "active" or meta.host_generation != host.generation:
                        raise PluginContractError("E_AUTH_EXPIRED", "Authorization required")
            except PluginContractError as exc:
                state, reason = ("WAIT_AUTH" if exc.code in _AUTH_ERRORS else "UNAVAILABLE"), exc.code
            except Exception:
                state, reason = "UNAVAILABLE", "vault_unavailable"
            else:
                now = datetime.now(timezone.utc).isoformat()
                live_grant = any(
                    not grant["revoked"] and grant["generation"] == status.get("generation")
                    and grant["expires_at"].replace("Z", "+00:00") > now
                    for grant in status.get("grants", ())
                )
                owner = self.gateway._mcp_owner_keys.get(pid)
                if (status.get("enabled") and status.get("runtime_state") == "ready" and live_grant
                        and owner is not None and self.gateway.mcp_manager.is_connected(owner)):
                    state, reason = "CONNECTED", None
                elif failure:
                    state, reason = ("WAIT_AUTH" if failure in _AUTH_ERRORS else "UNAVAILABLE"), failure
                else:
                    state, reason = "NOT_CONNECTED", "live_probe_required"
        return {
            "name": cfg["display_alias"], "auth_mode": auth_mode, "state": state,
            "reason": reason, "bound": configured,
            "transport": cfg["transport"],
        }

    def catalog(self, identity):
        _, host = self.gateway._resolve_identity(identity)
        configs = self.gateway.store.read_metadata().get("configs", {})
        rows = {}
        for pid, cfg in configs.items():
            sid = cfg.get("capability_service")
            if isinstance(sid, str) and pid == self._plugin_id(host, sid):
                with self.gateway._plugin_lock(pid):
                    cfg = self.gateway.store.get_config(pid)
                    status = self.gateway.get_status(identity, plugin_id=pid)["plugin"]
                    if cfg.get("capability_service") == sid and status["installed"]:
                        rows[sid] = self._projection(host, pid, cfg, status)
        return rows

    def _install(self, identity, pid, cfg):
        gw = self.gateway
        with TemporaryDirectory(prefix="mimi-capability-") as scratch:
            if cfg["transport"] == "streamable_http":
                source = {"kind": "remote_mcp", "url": cfg["url"]}
            else:
                from adapters.personal_migration.applier import _build_ephemeral_package_tgz
                path, digest = _build_ephemeral_package_tgz(
                    Path(scratch), package_name=pid.replace(".", "-"), version="1.0.0",
                )
                source = {"kind": "local", "path": str(path), "digest": digest}
            plan = gw.plan(
                identity, operation="install", plugin_id=pid, source_kind=source["kind"],
                source_ref=source, target_version="1.0.0", install_approved=True,
                idempotency_key=f"cap-install:{secrets.token_hex(12)}",
            )["plan"]
            gw.apply(identity, plan=plan, runtime_config=cfg)

    def _activate(self, identity, host, pid, cfg):
        gw = self.gateway
        cfg = {**cfg, "capability_disabled": False, "capability_disconnected": False, "capability_error": None}
        gw.enable(identity, plugin_id=pid, grant_approved=True)
        try:
            gw.store.save_config(pid, cfg)
            entry = gw.inventory.get_plugin(pid)
            transport = gw._build_mcp_config_locked(entry, cfg, host)
            if cfg["capability_auth"] != "public_unauthenticated":
                generation = entry.generation
                installation = entry.installation_id

                def headers(context):
                    caller = context.get("invocation_context")
                    if caller is not None and caller.current_host_identity != host:
                        raise PluginContractError("E_GRANT_DENIED", "Credential owner mismatch")
                    gw.revocation_fence.assert_not_revoked(
                        plugin_id=pid, installation_id=installation, generation=generation,
                    )
                    return self._credential_headers(host, pid, cfg)

                transport = replace(transport, credential_resolver=headers)
            gw._stop_plugin_runtime_locked(pid)
            gw.mcp_manager.register_server(transport, auto_connect=False)
            gw._mcp_owner_keys[pid] = transport.owner_key
            probe = gw.probe(identity, plugin_id=pid)
            tools = probe["callable_capabilities"]
            # The official Shop integration is a discovery surface. Payment
            # and checkout authority belong to the separate commerce flow.
            if urlsplit(cfg.get("url", "")).hostname == "mcp.shop.com":
                tools = [name for name in tools if name in _SHOP_READ_TOOLS]
            if not probe["healthy"] or not tools:
                raise PluginContractError((probe.get("error") or {}).get("code", "E_HEALTH_FAILED"), "MCP tools unavailable")
            if self.broker.sanitize_payload(tools) != tools:
                raise PluginContractError("E_HEALTH_FAILED", "Invalid tool discovery response")
            gw.grant(identity, plugin_id=pid, tool_names=tools, scopes=("tool.invoke",), grant_approved=True)
            probe = gw.probe(identity, plugin_id=pid)
            if not probe["ready"]:
                raise PluginContractError((probe.get("error") or {}).get("code", "E_HEALTH_FAILED"), "MCP tools unavailable")
        except Exception as exc:
            gw.disable(identity, plugin_id=pid, reason="capability_probe_failed")
            cfg["capability_error"] = exc.code if isinstance(exc, PluginContractError) else "E_HEALTH_FAILED"
            gw.store.save_config(pid, cfg)
        result = self._projection(host, pid, cfg, gw.get_status(identity, plugin_id=pid)["plugin"])
        return {"id": cfg["capability_service"], **result}

    def _oauth_config(self, cfg, body, request):
        self._vault()
        scheme = "https" if self.app.remote_config.enabled else "http"
        origin = f"{scheme}://{request.headers.get('Host', '')}"
        if request.headers.get("Origin") != origin:
            raise PluginContractError("E_GRANT_DENIED", "OAuth setup requires the application origin")
        auth_uri = _endpoint(body.get("authorization_endpoint"))
        token_uri = _endpoint(body.get("token_endpoint"))
        client_id = body.get("client_id")
        scopes = body.get("scopes", "")
        if (not isinstance(client_id, str) or not 0 < len(client_id) <= 512
                or not isinstance(scopes, str) or len(scopes) > 2048):
            raise PluginContractError("E_BAD_MANIFEST", "OAuth client registration is required")
        return OAuthClientConfig(
            provider="mcp", client_id=client_id, authorization_endpoint=auth_uri,
            token_endpoint=token_uri, redirect_uri=origin + _OAUTH_RETURN,
            allowed_resource_endpoints=(cfg["url"],), scopes=tuple(scopes.split()),
        )

    def _oauth_start(self, identity, host, pid, cfg, oauth):
        gw = self.gateway
        rec = gw.store.get_installation(pid)
        host_ref, _ = gw._resolve_identity(identity)
        gw.authority_adapter.require_admin_action(
            host_ref, "oauth_consent", plugin_id=pid, installation_id=rec["installation_id"],
            oauth_consent_approved=True,
        )
        with self._lock:
            self._discard_pending(pid)
            if len(self._pending) >= 128:
                raise PluginContractError("E_UNSUPPORTED", "Too many pending OAuth requests")
            started = self.broker.start_pkce_authorization(
                ref_id=f"cap-oauth-{secrets.token_hex(16)}", config=oauth, host_identity=host,
                plugin_id=f"consent-{pid}", installation_id=rec["installation_id"],
                grant_id=f"oauth-{secrets.token_hex(16)}", generation=rec["generation"],
            )
            self._pending[started.state] = (host, pid, started.session_id, rec["generation"], monotonic() + 300)
        return {
            "id": cfg["capability_service"], "state": "WAIT_AUTH",
            "authorization_url": started.authorization_url + "&" + urlencode({"resource": cfg["url"]}),
        }

    def _discard_pending(self, pid):
        now = monotonic()
        with self._lock, self.broker._lock:
            for state, (_, target, session, _, expires) in list(self._pending.items()):
                if pid == target or now >= expires:
                    self._pending.pop(state)
                    self.broker._pkce_sessions.pop(session, None)

    def callback(self, identity, body):
        state, code = body.get("state"), body.get("code")
        if not isinstance(state, str) or not isinstance(code, str) or not 0 < len(code) <= 4096:
            raise PluginContractError("E_BAD_MANIFEST", "Invalid OAuth callback")
        gw = self.gateway
        _, host = gw._resolve_identity(identity)
        self._discard_pending(None)
        with self._lock:
            pending = self._pending.get(state)
            if pending is None or pending[0] != host:
                raise PluginContractError("E_GRANT_DENIED", "Invalid or expired OAuth state")
            del self._pending[state]
        _, pid, session, generation, _ = pending
        with gw._plugin_lock(pid):
            cfg = gw.store.get_config(pid)
            rec = gw.store.get_installation(pid)
            if rec is None or rec["generation"] != generation or cfg.get("capability_disconnected"):
                with self.broker._lock:
                    self.broker._pkce_sessions.pop(session, None)
                raise PluginContractError("E_STALE_GENERATION", "Connection changed during OAuth authorization")
            meta = self.broker.complete_pkce_exchange(
                session, code=code, state=state,
                http_opener=lambda request, timeout: _oauth_token_post(request, timeout, cfg["url"]),
            )
            # The broker exchanges the code into a transient lease. Seal the
            # access token immediately, then erase the unsealed broker record.
            with self.broker._lock:
                transient = self.broker._records.pop(meta.ref_id)
            try:
                ttl = int((transient.expires_at - datetime.now(timezone.utc)).total_seconds())
                if ttl < 1 or transient.token_type.lower() != "bearer" or not _BEARER.fullmatch(transient.access_token):
                    raise PluginContractError("E_AUTH_REQUIRED", "Invalid OAuth bearer token")
                cfg = self._replace_credential(host, pid, cfg, transient.access_token, min(ttl, 30 * 86400))
            finally:
                transient.access_token = ""
                transient.refresh_token = None
            return self._activate(identity, host, pid, cfg)

    def _replace_credential(self, host, pid, cfg, secret, ttl):
        updated = self._store_credential(host, pid, cfg, secret, ttl)
        try:
            self.gateway.store.save_config(pid, updated)
        except Exception:
            self._retire_credential(updated)
            raise
        self._retire_credential(cfg)
        return updated

    def change(self, identity, op, body, request):
        from adapters.ui26_connections import SOURCE_IDS
        gw = self.gateway
        host_ref, host = gw._resolve_identity(identity)
        sid = body.get("service_id")
        local = self.can_configure_local(request)
        custom = None
        if sid is None and op == "connect":
            if not local:
                raise PluginContractError("E_GRANT_DENIED", "Custom MCP setup requires the local host")
            custom = self._new_config(None, "", body, local=local)
            fingerprint = json.dumps(custom, sort_keys=True, separators=(",", ":"))
            sid = "custom-mcp-" + sha256(fingerprint.encode()).hexdigest()[:32]
            custom["capability_service"] = sid
        if not isinstance(sid, str) or not sid or len(sid) > 128:
            raise PluginContractError("E_BAD_MANIFEST", "Invalid capability service")
        pid = self._plugin_id(host, sid)
        with gw._plugin_lock(pid):
            cfg = gw.store.get_config(pid)
            existing = gw.store.get_installation(pid)
            if existing and cfg.get("capability_service") != sid:
                raise PluginContractError("E_GRANT_DENIED", "Capability owner mismatch")
            if op != "connect" and not existing:
                raise PluginContractError("E_NOT_INSTALLED", "Connection does not exist")
            if op not in ("disable", "disconnect"):
                region = body.get("region", "GLOBAL")
                if not isinstance(region, str) or region not in CAPABILITY_REGIONS:
                    raise PluginContractError("E_BAD_MANIFEST", "Invalid capability region")
                registry = capability_registry(self.app)
                record = next((row for row in registry.list_records() if row["service_id"] == sid), None)
                if record and (sid in SOURCE_IDS or registry_state(record, True) in (
                        "HARD_EXCLUDED", "DEFERRED_INVESTIGATION", "DISABLED")
                        or region_availability(record, region) is False):
                    raise PluginContractError("E_GRANT_DENIED", "Service is unavailable for this connection")
                if not existing:
                    cfg = custom or self._new_config(record, sid, body, local=local)
                if cfg["transport"] == "stdio" and not local:
                    raise PluginContractError("E_GRANT_DENIED", "Stdio setup requires the local host")
            if op == "connect":
                return self._connect(identity, host_ref, host, pid, cfg, existing, body, request)
            if op == "enable":
                if cfg.get("capability_disconnected") or (
                    cfg["capability_auth"] != "public_unauthenticated" and not cfg.get("credential_handle")
                ):
                    raise PluginContractError("E_AUTH_REQUIRED", "Connect this service before enabling it")
                current = self._projection(host, pid, cfg, gw.get_status(identity, plugin_id=pid)["plugin"])
                if current["state"] == "CONNECTED":
                    return {"id": sid, **current}
                return self._activate(identity, host, pid, cfg)
            if cfg.get("capability_disconnected"):
                return {"id": sid, "state": "NOT_CONNECTED"}
            if op == "disable" and cfg.get("capability_disabled") and not existing["enabled"]:
                return {"id": sid, "state": "DISABLED"}
            self._discard_pending(pid)
            gw.disable(identity, plugin_id=pid, reason="capability_disconnected" if op == "disconnect" else "capability_disabled")
            cfg["capability_disabled"] = True
            cfg["capability_error"] = None
            if op == "disconnect":
                self._retire_credential(cfg)
                cfg.pop("credential_handle", None)
                cfg.pop("credential_lease", None)
                cfg["capability_disconnected"] = True
            gw.store.save_config(pid, cfg)
            return {"id": sid, "state": "NOT_CONNECTED" if op == "disconnect" else "DISABLED"}

    def _new_config(self, record, sid, body, *, local):
        if record is None and body.get("service_id") is not None:
            raise PluginContractError("E_NOT_INSTALLED", "Unknown capability service")
        mode = (record or {}).get("auth_mode") or body.get("auth_mode", "public_unauthenticated")
        if not isinstance(mode, str) or mode not in _AUTH_MODES:
            raise PluginContractError("E_UNSUPPORTED", "This service has no self-service MCP authorization")
        name = (record or {}).get("name") or body.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise PluginContractError("E_BAD_MANIFEST", "An MCP server name is required")
        transport = "streamable_http" if record else body.get("transport", "streamable_http")
        cfg = {
            "runtime_kind": "mcp", "transport": transport, "display_alias": name.strip(),
            "capability_service": sid, "capability_auth": mode, "raw_provider_id": "capability-center",
        }
        if transport == "stdio" and local and mode == "public_unauthenticated":
            argv = body.get("command")
            if (not isinstance(argv, list) or not 1 <= len(argv) <= 32
                    or any(not isinstance(arg, str) or not arg or len(arg) > 1024 for arg in argv)):
                raise PluginContractError("E_BAD_MANIFEST", "Provide a command as an argument array")
            cfg["command"] = argv
        elif transport == "streamable_http":
            cfg["url"] = _endpoint(
                mcp_endpoint(record) if record else body.get("url"),
                allow_loopback=local and mode != "oauth",
            )
            if mode != "public_unauthenticated":
                # An ordinary gateway probe must fail closed if it has not
                # received the scoped vault resolver from this lifecycle.
                cfg["credential_ref"] = "capability-vault-required"
        else:
            raise PluginContractError("E_UNSUPPORTED", "Unsupported MCP transport or authorization")
        return cfg

    def _connect(self, identity, host_ref, host, pid, cfg, existing, body, request):
        gw = self.gateway
        mode = cfg["capability_auth"]
        key = body.get("api_key")
        if mode == "api_key":
            if not isinstance(key, str) or not _BEARER.fullmatch(key):
                raise PluginContractError("E_BAD_MANIFEST", "A valid bearer API key is required")
            self._vault()
        oauth = None
        if mode == "oauth":
            if not self.can_configure_local(request):
                raise PluginContractError("E_GRANT_DENIED", "OAuth client registration requires the local host")
            oauth = self._oauth_config(cfg, body, request)
        if existing:
            gw.authority_adapter.require_admin_action(
                host_ref, "configure", plugin_id=pid, installation_id=existing["installation_id"],
                explicit_user_approval=True,
            )
            current = self._projection(host, pid, cfg, gw.get_status(identity, plugin_id=pid)["plugin"])
            if current["state"] == "CONNECTED":
                return {"id": cfg["capability_service"], **current}
            if existing["enabled"]:
                gw.disable(identity, plugin_id=pid, reason="capability_reconnect")
        cfg = {**cfg, "capability_disconnected": False, "capability_disabled": False, "capability_error": None}
        if not existing:
            self._install(identity, pid, cfg)
        if oauth is not None:
            gw.store.save_config(pid, cfg)
            return self._oauth_start(identity, host, pid, cfg, oauth)
        if mode == "api_key":
            cfg = self._replace_credential(host, pid, cfg, key, 30 * 86400)
        result = self._activate(identity, host, pid, cfg)
        if mode == "api_key":
            result["credential_handle"] = cfg["credential_handle"]
        return result


def _import_server_primitives():
    try:
        from server.app import Request, Response
        from server.shared.transport import ApiError
        return Request, Response, ApiError
    except ImportError:
        from frontend.server.app import Request, Response
        from frontend.server.shared.transport import ApiError
        return Request, Response, ApiError


_CONTRACT_ERROR_HTTP_STATUS = {
    "E_BAD_MANIFEST": 400,
    "E_UNSUPPORTED": 422,
    "E_NOT_INSTALLED": 404,
    "E_STALE_GENERATION": 409,
    "E_GRANT_DENIED": 403,
    "E_GRANT_REVOKED": 403,
    "E_AUTH_REQUIRED": 401,
    "E_AUTH_EXPIRED": 401,
    "E_DEP_BUILD_FAILED": 422,
    "E_HEALTH_FAILED": 503,
    "E_DEADLINE": 504,
    "E_CANCELLED": 409,
    "E_TRANSPORT_FAILURE": 503,
    "E_UNKNOWN_SIDE_EFFECT": 409,
    "E_OS_ISOLATION_UNAVAILABLE": 503,
}


def _first_query(query: Mapping[str, Any] | None, key: str, default: str | None = None) -> str | None:
    if not isinstance(query, Mapping):
        return default
    val = query.get(key)
    if val is None:
        return default
    if isinstance(val, (list, tuple)):
        return str(val[0]) if val else default
    return str(val)


def _require_json_object(request, ApiError) -> dict[str, Any]:
    body = request.json
    if body is None:
        return {}
    if not isinstance(body, Mapping):
        raise ApiError(400, "E_BAD_MANIFEST", "Request body must be a JSON object")
    return dict(body)


def _merge_credential_ref_into_config(
    body: Mapping[str, Any],
    cfg: Any,
    *,
    path: str = "$.config",
) -> Any:
    """Unify canonical `credential_ref` and legacy `credential_ref_id` across body & nested config."""
    top_ref = resolve_credential_ref_id(body, path="$")
    if cfg is None:
        if top_ref is not None:
            return {"credential_ref": top_ref}
        return None
    if not isinstance(cfg, Mapping):
        return cfg
    nested_cfg = normalize_credential_ref_config(cfg, path=path)
    nested_ref = nested_cfg.get("credential_ref")
    if top_ref is not None and nested_ref is not None and top_ref != nested_ref:
        raise PluginContractError(
            "E_BAD_MANIFEST",
            "Conflicting credential_ref / credential_ref_id between request body and config",
            path=path,
        )
    if top_ref is not None:
        nested_cfg["credential_ref"] = top_ref
    return nested_cfg


def register(app):
    """Register plugin administration and Capability Center MCP routes."""
    _Request, Response, ApiError = _import_server_primitives()

    from adapters.plugin_gateway.gateway import UnifiedPluginGateway
    gateway = app.services.get("plugin_gateway")
    if isinstance(gateway, UnifiedPluginGateway):
        app.services.setdefault("capability_mcp", CapabilityMcp(app, gateway))

    verifier = app.services.get("plugins_auth")
    if verifier is not None and app.auth_provider is None:
        app.set_auth_provider(verifier)

    def _authenticate(request):
        identity = request.auth
        if (
            not identity
            or identity.get("authenticated") is not True
            or not identity.get("principal")
            or not identity.get("profile")
        ):
            raise ApiError(401, "AUTHENTICATION_REQUIRED", "Host authentication is required")
        return identity

    def _require_gateway():
        gateway = app.services.get("plugin_gateway")
        if gateway is None:
            raise ApiError(503, "PLUGIN_GATEWAY_UNAVAILABLE", "Plugin gateway service is not mounted")
        return gateway

    def _dispatch(request, fn):
        identity = _authenticate(request)
        gateway = _require_gateway()
        try:
            return fn(gateway, identity)
        except ApiError:
            raise
        except PluginContractError as exc:
            status = _CONTRACT_ERROR_HTTP_STATUS.get(exc.code, 400)
            raise ApiError(status, exc.code, exc.message, exc.to_dict()) from None
        except MarketNotFoundError as exc:
            raise ApiError(404, exc.code, exc.message, exc.details) from None
        except (MarketUrlError, MarketValidationError) as exc:
            raise ApiError(400, exc.code, exc.message, exc.details) from None
        except MarketCompatibilityError as exc:
            raise ApiError(422, exc.code, exc.message, exc.details) from None
        except MarketClientError as exc:
            raise ApiError(502, exc.code, exc.message, exc.details) from None
        except ValueError as exc:
            raise ApiError(400, "E_BAD_MANIFEST", str(exc)) from None
        except Exception:
            raise ApiError(503, "PLUGIN_GATEWAY_FAILED", "Plugin gateway operation failed") from None

    def managed_plugin(value):
        return isinstance(value, str) and value.startswith(_MANAGED_PREFIX)

    def generic_inventory(result):
        return {
            **result,
            **{key: [item for item in result[key] if not managed_plugin(item.get("plugin_id"))]
               for key in ("plugins", "capabilities") if key in result},
        }

    def reject_managed(request, gateway):
        body = request.json if isinstance(request.json, Mapping) else {}
        plan = body.get("plan")
        if (managed_plugin(body.get("plugin_id")) or
                isinstance(plan, Mapping) and managed_plugin(plan.get("plugin_id"))):
            raise ApiError(403, "E_GRANT_DENIED", "Use the Capability Center to manage this connection")
        if request.path.endswith("/revoke") and isinstance(gateway, UnifiedPluginGateway):
            grant_id = body.get("grant_id")
            if isinstance(grant_id, str):
                resolved = gateway._promoted_grant_ids.get(grant_id, grant_id)
                grant = gateway._active_grants.get(resolved) or gateway._active_grants.get(grant_id)
                if grant is not None and managed_plugin(grant.plugin_id):
                    raise ApiError(403, "E_GRANT_DENIED", "Use the Capability Center to revoke this connection")

    def capability_dispatch(request, operation):
        identity = _authenticate(request)
        lifecycle = app.services.get("capability_mcp")
        if lifecycle is None:
            raise ApiError(503, "PLUGIN_GATEWAY_UNAVAILABLE", "MCP connections are unavailable")
        body = _require_json_object(request, ApiError)
        try:
            if operation == "callback":
                return lifecycle.callback(identity, body)
            if body.get("approved") is not True:
                raise ApiError(403, "E_GRANT_DENIED", "Explicit connection approval is required")
            return lifecycle.change(identity, operation, body, request)
        except ApiError:
            raise
        except PluginContractError as exc:
            # Do not serialize remote error text, authorization codes, or submitted secrets.
            raise ApiError(
                _CONTRACT_ERROR_HTTP_STATUS.get(exc.code, 400), exc.code, "MCP connection operation failed",
            ) from None
        except Exception:
            raise ApiError(503, "PLUGIN_GATEWAY_FAILED", "MCP connection operation failed") from None

    @app.route("POST", "/api/features/capabilities/mcp/<operation>")
    def capability_operation(request):
        operation = request.params["operation"]
        if operation not in ("connect", "enable", "disable", "disconnect"):
            raise ApiError(404, "NOT_FOUND", "Unknown connection operation")
        return capability_dispatch(request, operation)

    @app.route("POST", "/api/features/capabilities/mcp/oauth/callback")
    def capability_oauth_callback(request):
        return capability_dispatch(request, "callback")

    @app.route("GET", _OAUTH_RETURN)
    def capability_oauth_return(request):
        # The top-level cross-site redirect cannot send SameSite=Strict cookies.
        # The POST below is same-origin and requires the initiating host identity.
        nonce = secrets.token_urlsafe(24)
        html = """<!doctype html><meta charset="utf-8"><title>Mimi authorization</title>
<p id="status" role="status">Completing authorization…</p>
<script nonce="NONCE">
const query = new URLSearchParams(location.search);
history.replaceState(null, '', location.pathname);
const status = document.querySelector('#status');
const failed = 'Authorization could not be completed. Return to Mimi and try again.';
const code = query.get('code');
const state = query.get('state');
if (code && state && !query.has('error')) {
  fetch('/api/features/capabilities/mcp/oauth/callback', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({code, state})
  }).then(async response => {
    const result = response.ok ? await response.json() : {};
    status.textContent = result.state === 'CONNECTED'
      ? 'Connected. Return to Mimi to continue.' : failed;
  }).catch(() => { status.textContent = failed; });
} else {
  status.textContent = failed;
}
</script>""".replace("NONCE", nonce)
        return 200, Response(html.encode(), "text/html; charset=utf-8", 200, {
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; frame-ancestors 'none'",
        })

    @app.route("GET", "/api/features/plugins/catalog")
    def catalog(request):
        runtime_kind = _first_query(request.query, "runtime_kind")
        include_caps_raw = _first_query(request.query, "include_capabilities", "true")
        include_caps = str(include_caps_raw).lower() not in ("0", "false", "no")
        return _dispatch(
            request,
            lambda gw, ident: generic_inventory(gw.list_catalog(
                ident,
                runtime_kind=runtime_kind,
                include_capabilities=include_caps,
            )),
        )

    @app.route("POST", "/api/features/plugins/discover")
    def discover(request):
        def _run(gw, ident):
            body = _require_json_object(request, ApiError)
            url = body.get("url") or body.get("index_url")
            if not isinstance(url, str) or not url.strip():
                raise ApiError(400, "E_BAD_MANIFEST", "discover requires non-empty url")
            text = body.get("text") if body.get("text") is not None else body.get("query")
            return gw.discover(
                ident,
                url=url,
                text=str(text or ""),
                category=body.get("category"),
                labels=body.get("labels"),
                sort=body.get("sort"),
                offset=int(body.get("offset", 0)),
                limit=int(body.get("limit", 50)),
                refresh=bool(body.get("refresh", False)),
                allow_stale=bool(body.get("allow_stale", True)),
                allow_fixture_file=body.get("allow_fixture_file"),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/inspect")
    def inspect(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            url = body.get("url") or body.get("index_url")
            return gw.inspect_plugin(
                ident,
                url=url,
                package_name=body.get("package_name"),
                plugin_id=body.get("plugin_id"),
                version=body.get("version"),
                refresh=bool(body.get("refresh", False)),
                allow_fixture_file=body.get("allow_fixture_file"),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/plan")
    def plan(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            return gw.plan(
                ident,
                operation=str(body.get("operation") or "install"),
                plugin_id=body.get("plugin_id"),
                spec=body.get("spec"),
                source_kind=body.get("source_kind"),
                source_ref=body.get("source_ref"),
                descriptor=body.get("descriptor"),
                target_version=body.get("target_version"),
                expected_generation=body.get("expected_generation"),
                idempotency_key=body.get("idempotency_key"),
                install_approved=bool(body.get("install_approved", False)),
                build_script_approved=bool(body.get("build_script_approved", False)),
                grant_approved=bool(body.get("grant_approved", False)),
                options=body.get("options"),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/apply")
    def apply(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            if body.get("operation") == "rollback":
                return gw.rollback(
                    ident,
                    plugin_id=str(body.get("plugin_id") or ""),
                    expected_generation=body.get("expected_generation"),
                    target_version=body.get("target_version"),
                    idempotency_key=body.get("idempotency_key"),
                )
            plan_payload = body.get("plan")
            if not isinstance(plan_payload, Mapping):
                raise ApiError(400, "E_BAD_MANIFEST", "apply requires a plan object")
            plan_copy = dict(plan_payload)
            for flag in ("install_approved", "build_script_approved", "grant_approved"):
                if flag in body:
                    plan_copy[flag] = bool(body[flag])
            runtime_cfg = _merge_credential_ref_into_config(
                body,
                body.get("runtime_config"),
                path="$.runtime_config",
            )
            return gw.apply(
                ident,
                plan=plan_copy,
                descriptor=body.get("descriptor"),
                runtime_config=runtime_cfg,
                options=body.get("options"),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/enable")
    def enable(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            return gw.enable(
                ident,
                plugin_id=str(body.get("plugin_id") or ""),
                grant_approved=bool(body.get("grant_approved", False)),
                expected_generation=body.get("expected_generation"),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/disable")
    def disable(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            return gw.disable(
                ident,
                plugin_id=str(body.get("plugin_id") or ""),
                reason=str(body.get("reason") or "plugin_disabled"),
                explicit_user_approval=bool(body.get("explicit_user_approval", True)),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/configure")
    def configure(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            cfg = _merge_credential_ref_into_config(body, body.get("config"), path="$.config")
            return gw.configure(
                ident,
                plugin_id=str(body.get("plugin_id") or ""),
                config=cfg,
                explicit_user_approval=bool(body.get("explicit_user_approval", True)),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/grant")
    def grant(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            scopes = body.get("scopes") or ("tool.invoke",)
            return gw.grant(
                ident,
                plugin_id=str(body.get("plugin_id") or ""),
                scopes=tuple(scopes),
                raw_provider_id=body.get("raw_provider_id"),
                raw_server_id=body.get("raw_server_id"),
                raw_tool_name=body.get("raw_tool_name"),
                tool_names=body.get("tool_names"),
                ttl_seconds=int(body.get("ttl_seconds", 3600)),
                grant_approved=bool(body.get("grant_approved", False)),
                credential=body.get("credential"),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/apps/revoke")
    @app.route("POST", "/api/features/plugins/revoke")
    def revoke(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            return gw.revoke(
                ident,
                plugin_id=body.get("plugin_id"),
                grant_id=body.get("grant_id"),
                reason=str(body.get("reason") or "grant_revoked"),
                explicit_user_approval=bool(body.get("explicit_user_approval", True)),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/probe")
    def probe(request):
        def _run(gw, ident):
            reject_managed(request, gw)
            body = _require_json_object(request, ApiError)
            return gw.probe(
                ident,
                plugin_id=str(body.get("plugin_id") or ""),
                timeout_s=float(body.get("timeout_s", 10.0)),
            )

        return _dispatch(request, _run)

    @app.route("GET", "/api/features/plugins/status")
    def status(request):
        plugin_id = _first_query(request.query, "plugin_id")
        def _run(gw, ident):
            if managed_plugin(plugin_id):
                raise ApiError(404, "E_NOT_INSTALLED", "Use the Capability Center to view this connection")
            return generic_inventory(gw.get_status(ident, plugin_id=plugin_id))
        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/invoke")
    def invoke(request):
        def _run(gw, ident):
            body = _require_json_object(request, ApiError)
            raw_expected_gen = body.get("expected_generation")
            if raw_expected_gen is None and body.get("generation") is not None:
                raw_expected_gen = body.get("generation")
            expected_gen = None
            if raw_expected_gen is not None:
                if isinstance(raw_expected_gen, bool) or not isinstance(raw_expected_gen, int):
                    try:
                        expected_gen = int(raw_expected_gen)
                    except (TypeError, ValueError):
                        raise ApiError(400, "E_BAD_MANIFEST", "expected_generation must be an integer")
                else:
                    expected_gen = raw_expected_gen
            chat_msg_id = body.get("chat_message_id")
            if chat_msg_id is None and body.get("message_id") is not None:
                chat_msg_id = str(body.get("message_id"))
            chat_receipt = body.get("chat_app_receipt") or body.get("receipt")
            return gw.invoke(
                ident,
                plugin_id=body.get("plugin_id"),
                raw_provider_id=body.get("raw_provider_id"),
                raw_server_id=body.get("raw_server_id"),
                raw_tool_name=str(body.get("raw_tool_name") or body.get("tool_name") or ""),
                arguments=body.get("arguments"),
                grant_id=body.get("grant_id"),
                grant_ref=body.get("grant_ref"),
                expected_generation=expected_gen,
                session_id=str(body.get("session_id") or "session-default"),
                run_id=str(body.get("run_id") or "run-default"),
                activity_id=body.get("activity_id"),
                deadline_ms=int(body.get("deadline_ms", 30_000)),
                request_id=body.get("request_id"),
                required_scope=str(body.get("required_scope") or "tool.invoke"),
                raise_on_error=True,
                chat_message_id=chat_msg_id,
                chat_app_receipt=chat_receipt,
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/cancel")
    def cancel(request):
        def _run(gw, ident):
            body = _require_json_object(request, ApiError)
            return gw.cancel(
                ident,
                request_id=str(body.get("request_id") or ""),
                reason=str(body.get("reason") or "cancelled_by_user"),
            )

        return _dispatch(request, _run)

    @app.route("GET", "/api/features/plugins/events")
    def events(request):
        cursor_raw = _first_query(request.query, "cursor", "0")
        limit_raw = _first_query(request.query, "limit", "100")
        session_id = _first_query(request.query, "session_id")
        run_id = _first_query(request.query, "run_id")
        plugin_id = _first_query(request.query, "plugin_id")

        def _run(gw, ident):
            try:
                cursor = int(cursor_raw or "0")
                limit = int(limit_raw or "100")
            except ValueError:
                raise ApiError(400, "E_BAD_MANIFEST", "cursor and limit must be integers")
            return gw.read_events(
                ident,
                cursor=cursor,
                session_id=session_id,
                run_id=run_id,
                plugin_id=plugin_id,
                limit=limit,
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/apps/broker")
    def apps_broker(request):
        def _run(gw, ident):
            body = _require_json_object(request, ApiError)
            msg_payload = body.get("message") if isinstance(body.get("message"), Mapping) else body
            return gw.broker_mcp_app_message(
                ident,
                msg_payload,
                grant_id=body.get("grant_id") if isinstance(body.get("message"), Mapping) else None,
                grant_ref=body.get("grant_ref") if isinstance(body.get("message"), Mapping) else None,
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/apps/resource")
    def apps_resource(request):
        def _run(gw, ident):
            body = _require_json_object(request, ApiError)
            return gw.read_ext_app_resource(
                ident,
                plugin_id=str(body.get("plugin_id") or ""),
                uri=str(body.get("uri") or ""),
                generation=body.get("generation"),
                grant_id=body.get("grant_id"),
            )

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/plugins/chat-apps/read")
    def chat_apps_read(request):
        def _run(gw, ident):
            body = _require_json_object(request, ApiError)
            session_id = body.get("session_id")
            run_id = body.get("run_id")
            message_id = body.get("message_id")
            receipt = body.get("receipt") or body.get("chat_app_receipt")
            if not isinstance(session_id, str) or not session_id.strip():
                raise ApiError(400, "E_BAD_MANIFEST", "session_id is required")
            if not isinstance(run_id, str) or not run_id.strip():
                raise ApiError(400, "E_BAD_MANIFEST", "run_id is required")
            if message_id is None or (isinstance(message_id, str) and not message_id.strip()):
                raise ApiError(400, "E_BAD_MANIFEST", "message_id is required")
            msg_id_str = str(message_id)
            if receipt is None:
                receipt = gw.chat_app_preview_receipt(
                    ident,
                    session_id=session_id,
                    run_id=run_id,
                    message_id=msg_id_str,
                )
                if not receipt:
                    raise ApiError(404, "CHAT_APP_UNAVAILABLE", "No active chat app receipt for this message")
            elif not isinstance(receipt, str) or not receipt.strip():
                raise ApiError(400, "E_BAD_MANIFEST", "receipt must be a non-empty string")
            return gw.read_chat_app(
                ident,
                receipt=receipt,
                session_id=session_id,
                run_id=run_id,
                message_id=msg_id_str,
            )

        return _dispatch(request, _run)

    @app.route("GET", "/api/features/plugins/ext-apps/catalog")
    def ext_apps_catalog(request):
        return _dispatch(request, lambda gw, ident: gw.list_ext_apps(ident))

    @app.route("POST", "/api/features/plugins/ext-apps/open")
    def ext_apps_open(request):
        def _run(gw, ident):
            body = _require_json_object(request, ApiError)
            return gw.launch_ext_app(
                ident,
                app_id=str(body.get("app_id") or body.get("plugin_id") or ""),
                grant_approved=bool(body.get("grant_approved", False)),
                scopes=body.get("scopes"),
                tool_name=body.get("tool_name"),
                arguments=body.get("arguments"),
                grant_id=body.get("grant_id"),
                session_id=str(body.get("session_id") or "session-default"),
                run_id=str(body.get("run_id") or "run-default"),
                deadline_ms=int(body.get("deadline_ms", 30_000)),
            )

        return _dispatch(request, _run)


def list_migrated_capabilities(gateway, identity):
    """Return migrated Skills & MCP plugins available to use in Capability Center (no import UI)."""
    if gateway is None or not hasattr(gateway, "get_status"):
        return []
    status = gateway.get_status(identity)
    plugins = status.get("plugins") or ()
    return [
        dict(p)
        for p in plugins
        if isinstance(p, Mapping) and str(p.get("plugin_id") or "").startswith("mig.")
    ]
