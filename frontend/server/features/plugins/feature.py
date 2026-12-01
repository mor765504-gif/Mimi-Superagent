"""UI26 browser boundary for Unified Plugin Gateway (`/api/features/plugins/*`, V17P-W06).

Mounts directly into `frontend/server/app.py` (`App`), enforces fail-closed host
authentication (`401 AUTHENTICATION_REQUIRED`), delegates exclusively to
`app.services.get('plugin_gateway')`, and maps sanitized W02 `PluginContractError`
codes onto HTTP `ApiError` responses without leaking credentials or stack traces.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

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
    """Register exact `/api/features/plugins/*` routes on a UI26 `App` instance."""
    _Request, _Response, ApiError = _import_server_primitives()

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

    @app.route("GET", "/api/features/plugins/catalog")
    def catalog(request):
        runtime_kind = _first_query(request.query, "runtime_kind")
        include_caps_raw = _first_query(request.query, "include_capabilities", "true")
        include_caps = str(include_caps_raw).lower() not in ("0", "false", "no")
        return _dispatch(
            request,
            lambda gw, ident: gw.list_catalog(
                ident,
                runtime_kind=runtime_kind,
                include_capabilities=include_caps,
            ),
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
        return _dispatch(request, lambda gw, ident: gw.get_status(ident, plugin_id=plugin_id))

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
