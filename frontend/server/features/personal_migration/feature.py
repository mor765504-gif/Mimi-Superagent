"""UI26 browser HTTP boundary for Personal AI Workspace Migration (`/api/features/migration/*`, V17M-W02).

Enforces:
- Fail-closed host authentication (`401 AUTHENTICATION_REQUIRED`).
- Host-bounded `allowed_roots` validation when `app.services['migration_allowed_roots']` is set.
- Exclusive delegation to `adapters.personal_migration` + `app.services['plugin_gateway']` (W01).
- Sanitized error mapping with zero raw secret or stack-trace leakage.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from adapters.personal_migration import (
    PersonalMigrationError,
    PersonalMigrationManager,
    SymlinkEscapeError,
    apply_migration,
    canonicalize_allowed_roots,
    plan_migration,
    rollback_migration,
    scan_personal_workspace,
    validate_path_within_roots,
)
from adapters.plugin_gateway.contracts import PluginContractError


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

_MIGRATION_ERROR_HTTP_STATUS = {
    "E_AUTH_REQUIRED": 401,
    "E_SYMLINK_ESCAPE": 403,
    "E_GRANT_DENIED": 403,
    "E_SECRET_LEAK_BLOCKED": 403,
    "E_NOT_FOUND": 404,
    "E_SCAN_NOT_FOUND": 404,
    "E_PLAN_NOT_FOUND": 404,
    "E_ITEM_NOT_FOUND": 404,
    "E_PLAN_CONFLICT": 409,
    "E_EXISTING_CONFLICT": 409,
    "E_DUPLICATE_SCHEDULER_OWNER": 409,
    "E_UNKNOWN_SIDE_EFFECT": 409,
    "E_UNSUPPORTED": 422,
    "E_DEADLINE": 422,
    "E_FILE_TOO_LARGE": 422,
    "E_GATEWAY_REQUIRED": 503,
    "E_BAD_MANIFEST": 400,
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


def register(app):
    """Register `/api/features/migration/{scan,plan,apply,rollback,status}` routes on UI26 `App`."""
    _Request, _Response, ApiError = _import_server_primitives()

    verifier = app.services.get("migration_auth") or app.services.get("plugins_auth")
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

    def _get_gateway(required: bool = False):
        gateway = app.services.get("plugin_gateway")
        if gateway is None and required:
            raise ApiError(503, "PLUGIN_GATEWAY_UNAVAILABLE", "UnifiedPluginGateway service is not mounted")
        return gateway

    def _get_manager():
        mgr = app.services.get("personal_migration")
        if mgr is None:
            mgr = PersonalMigrationManager(gateway=app.services.get("plugin_gateway"))
            app.services["personal_migration"] = mgr
        return mgr

    def _resolve_scan_roots(requested_roots: Any) -> list[str | Path]:
        host_ceiling = app.services.get("migration_allowed_roots")
        if host_ceiling is not None:
            ceiling_paths = canonicalize_allowed_roots(host_ceiling)
            if not requested_roots:
                return [str(p) for p in ceiling_paths]
            if not isinstance(requested_roots, Sequence) or isinstance(requested_roots, (str, bytes)):
                raise PersonalMigrationError("E_BAD_MANIFEST", "allowed_roots must be an array of paths")
            validated: list[str] = []
            for raw in requested_roots:
                real_p, _ = validate_path_within_roots(Path(str(raw)).expanduser(), ceiling_paths)
                validated.append(str(real_p))
            return validated

        if not isinstance(requested_roots, Sequence) or isinstance(requested_roots, (str, bytes)) or not requested_roots:
            raise PersonalMigrationError(
                "E_BAD_MANIFEST",
                "Explicit allowed_roots array is required when host migration_allowed_roots is not pre-configured",
                path="$.allowed_roots",
            )
        return list(requested_roots)

    def _dispatch(request, fn):
        identity = _authenticate(request)
        try:
            return fn(identity)
        except ApiError:
            raise
        except SymlinkEscapeError as exc:
            raise ApiError(403, exc.code, exc.message, exc.to_dict()) from None
        except PersonalMigrationError as exc:
            status = _MIGRATION_ERROR_HTTP_STATUS.get(exc.code, 400)
            raise ApiError(status, exc.code, exc.message, exc.to_dict()) from None
        except PluginContractError as exc:
            status = _CONTRACT_ERROR_HTTP_STATUS.get(exc.code, 400)
            raise ApiError(status, exc.code, exc.message, exc.to_dict()) from None
        except ValueError as exc:
            raise ApiError(400, "E_BAD_MANIFEST", str(exc)) from None
        except Exception:
            raise ApiError(503, "PERSONAL_MIGRATION_FAILED", "Personal migration operation failed") from None

    @app.route("POST", "/api/features/migration/scan")
    def migration_scan(request):
        def _run(identity):
            body = _require_json_object(request, ApiError)
            roots = _resolve_scan_roots(body.get("allowed_roots"))
            client_specs = body.get("client_specs")
            if client_specs is not None and not isinstance(client_specs, list):
                raise PersonalMigrationError("E_BAD_MANIFEST", "client_specs must be an array")
            report = scan_personal_workspace(
                allowed_roots=roots,
                client_specs=client_specs,
                host_label=str(body.get("host_label") or "local-host"),
                default_scope=str(body.get("default_scope") or "user"),
                default_account=str(body.get("default_account") or identity.get("account") or identity["profile"]),
                fail_on_symlink_escape=bool(body.get("fail_on_symlink_escape", False)),
            )
            mgr = _get_manager()
            mgr.record_scan(identity, report)
            return report.to_dict()

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/migration/plan")
    def migration_plan(request):
        def _run(identity):
            body = _require_json_object(request, ApiError)
            mgr = _get_manager()
            gateway = _get_gateway(required=False)

            raw_scan = body.get("scan_report")
            if isinstance(raw_scan, Mapping):
                scan_source: Any = raw_scan
            else:
                scan_obj = mgr.get_scan(identity, body.get("scan_id"))
                if scan_obj is None:
                    raise PersonalMigrationError(
                        "E_SCAN_NOT_FOUND",
                        "No scan report found; run /api/features/migration/scan first or supply scan_report",
                    )
                scan_source = scan_obj

            selected_ids = body.get("selected_ids")
            if selected_ids is not None and not isinstance(selected_ids, list):
                raise PersonalMigrationError("E_BAD_MANIFEST", "selected_ids must be an array of item_ids")

            resolutions = body.get("resolutions")
            if resolutions is not None and not isinstance(resolutions, Mapping):
                raise PersonalMigrationError("E_BAD_MANIFEST", "resolutions must be an object")

            plan = plan_migration(
                identity,
                scan_source,
                selected_ids,
                gateway=gateway,
                existing_routines=mgr.get_existing_routines(identity),
                known_plugin_origins=mgr.get_plugin_origins(identity),
                resolutions=resolutions,
                idempotency_key=body.get("idempotency_key"),
            )
            mgr.record_plan(identity, plan)
            return plan.to_dict()

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/migration/apply")
    def migration_apply(request):
        def _run(identity):
            body = _require_json_object(request, ApiError)
            gateway = _get_gateway(required=True)
            mgr = _get_manager()

            raw_plan = body.get("plan")
            if isinstance(raw_plan, Mapping):
                plan_source: Any = raw_plan
            else:
                plan_obj = mgr.get_plan(identity, body.get("plan_id"))
                if plan_obj is None:
                    raise PersonalMigrationError(
                        "E_PLAN_NOT_FOUND",
                        "No migration plan found; run /api/features/migration/plan first or supply plan",
                    )
                plan_source = plan_obj

            receipt = apply_migration(
                gateway,
                identity,
                plan_source,
                idempotency_key=body.get("idempotency_key"),
                install_approved=bool(body.get("install_approved", False)),
                grant_approved=bool(body.get("grant_approved", False)),
                enable_approved=bool(body.get("enable_approved", False)),
                run_probe=bool(body.get("run_probe", False)),
                credential_refs=body.get("credential_refs") if isinstance(body.get("credential_refs"), Mapping) else None,
                activate_routines=bool(body.get("activate_routines", False)),
                source_quiesced_routines=body.get("source_quiesced_routines") or (),
                rollback_on_failure=bool(body.get("rollback_on_failure", True)),
                manager=mgr,
            )
            return receipt.to_dict()

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/migration/rollback")
    def migration_rollback(request):
        def _run(identity):
            body = _require_json_object(request, ApiError)
            gateway = _get_gateway(required=True)
            mgr = _get_manager()

            target = body.get("migration_id") or body.get("receipt")
            if not target:
                raise PersonalMigrationError(
                    "E_BAD_MANIFEST",
                    "Specify migration_id or receipt to roll back",
                )
            rb = rollback_migration(gateway, identity, target, manager=mgr)
            return rb.to_dict()

        return _dispatch(request, _run)

    @app.route("GET", "/api/features/migration/status")
    def migration_status(request):
        migration_id = _first_query(request.query, "migration_id")

        def _run(identity):
            mgr = _get_manager()
            gateway = _get_gateway(required=False)
            if migration_id:
                rec = mgr.get_receipt(identity, migration_id)
                return {
                    **mgr.get_status(identity, gateway=gateway),
                    "migration": rec.to_dict(),
                }
            return mgr.get_status(identity, gateway=gateway)

        return _dispatch(request, _run)
