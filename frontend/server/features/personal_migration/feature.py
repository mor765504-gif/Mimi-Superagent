"""UI26 browser HTTP boundary for Personal AI Workspace Migration (`/api/features/migration/*`, V17M-W02).

Enforces:
- Fail-closed host authentication (`401 AUTHENTICATION_REQUIRED`).
- Host-authorized local roots, optionally scoped by principal and profile.
- Exclusive delegation to `adapters.personal_migration` + `app.services['plugin_gateway']` (W01).
- Sanitized error mapping with zero raw secret or stack-trace leakage.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from threading import Lock
from typing import Any

from adapters.personal_migration import (
    PersonalMigrationError,
    PersonalMigrationManager,
    ScanReport,
    SymlinkEscapeError,
    apply_migration,
    canonical_json_sha256,
    canonicalize_allowed_roots,
    compute_coverage_summary,
    compute_source_digest,
    conversations_to_migration_items,
    detect_and_parse_conversation_export,
    normalize_hermes_source,
    parse_grok_bot_export,
    parse_quick_memory_text,
    plan_migration,
    rollback_migration,
    safe_read_text_readonly,
    scan_hermes_agent_source,
    scan_personal_workspace,
    validate_path_within_roots,
)
from adapters.personal_migration.models import utc_now_iso
from adapters.personal_migration.scanner import safe_read_bytes_readonly
from adapters.plugin_gateway.contracts import PluginContractError

from ...shared.transport import ApiError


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
    "E_DESTINATION_UNAVAILABLE": 503,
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


def _require_json_object(request) -> dict[str, Any]:
    body = request.json
    if body is None:
        return {}
    if not isinstance(body, Mapping):
        raise ApiError(400, "E_BAD_MANIFEST", "Request body must be a JSON object")
    return dict(body)


def register(app):
    """Register `/api/features/migration/{scan,plan,apply,rollback,status}` routes on UI26 `App`."""
    manager_lock = Lock()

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
        with manager_lock:
            mgr = app.services.get("personal_migration")
            if mgr is None:
                mgr = PersonalMigrationManager(gateway=app.services.get("plugin_gateway"))
                app.services["personal_migration"] = mgr
            return mgr

    def _resolve_scan_roots(identity, requested_roots: Any) -> list[Path]:
        host_ceiling = app.services.get("migration_allowed_roots")
        if isinstance(host_ceiling, Mapping):
            host_ceiling = host_ceiling.get((identity["principal"], identity["profile"]))
        elif host_ceiling is None:
            workspace = app.services.get("workspace_roots")
            sessions = identity.get("allowed_sessions")
            if callable(workspace) and isinstance(sessions, list):
                host_ceiling = [root for sid in sessions if (root := workspace(identity, sid))]
        if not host_ceiling:
            raise PersonalMigrationError("E_GRANT_DENIED", "The host has not authorized local import roots")
        ceiling_paths = canonicalize_allowed_roots(host_ceiling)
        if requested_roots is None or requested_roots == []:
            return list(ceiling_paths)
        if not isinstance(requested_roots, list) or not all(isinstance(root, str) for root in requested_roots):
            raise PersonalMigrationError("E_BAD_MANIFEST", "allowed_roots must be an array of paths")
        return [validate_path_within_roots(Path(root).expanduser(), ceiling_paths)[0] for root in requested_roots]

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
        except (TypeError, ValueError):
            raise ApiError(400, "E_BAD_MANIFEST", "Invalid migration input") from None
        except Exception:
            raise ApiError(503, "PERSONAL_MIGRATION_FAILED", "Personal migration operation failed") from None

    @app.route("POST", "/api/features/migration/scan")
    def migration_scan(request):
        def _run(identity):
            body = _require_json_object(request)
            roots = _resolve_scan_roots(identity, body.get("allowed_roots"))
            source_type = body.get("source_type")
            scope = str(body.get("default_scope") or "user")
            account = str(body.get("default_account") or identity.get("account") or identity["profile"])
            host_label = str(body.get("host_label") or "local-host")
            mgr = _get_manager()

            if source_type and str(source_type).strip().lower() not in ("auto", "workspace"):
                agent = normalize_hermes_source(str(source_type))
                target_path = body.get("source_path") or roots[0]
                items, src_digest = scan_hermes_agent_source(
                    agent,
                    target_path,
                    allowed_roots=roots,
                    scope=scope,
                    account=account,
                )
                sorted_items = tuple(sorted(items, key=lambda it: (it.source_client, it.scope, it.kind, it.name, it.item_id)))
                cov = compute_coverage_summary(sorted_items)
                scan_digest = canonical_json_sha256({
                    "source_type": agent,
                    "source_digest": src_digest,
                    "items": [i.to_dict() for i in sorted_items],
                })
                report = ScanReport(
                    scan_id=f"scan-{scan_digest[7:19]}",
                    scanned_at=utc_now_iso(),
                    host_label=host_label,
                    allowed_roots=tuple(str(r) for r in roots),
                    items=sorted_items,
                    blocked_paths=(),
                    coverage=cov,
                    scan_digest=scan_digest,
                )
                mgr.record_scan(identity, report)
                out = report.to_dict()
                out["source_type"] = agent
                out["source_digest"] = src_digest
                return out

            client_specs = body.get("client_specs")
            if client_specs is not None and not isinstance(client_specs, list):
                raise PersonalMigrationError("E_BAD_MANIFEST", "client_specs must be an array")
            report = scan_personal_workspace(
                allowed_roots=roots,
                client_specs=client_specs,
                host_label=host_label,
                default_scope=scope,
                default_account=account,
                fail_on_symlink_escape=bool(body.get("fail_on_symlink_escape", False)),
            )
            mgr.record_scan(identity, report)
            return report.to_dict()

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/migration/parse-import")
    def migration_parse_import(request):
        def _run(identity):
            body = _require_json_object(request)
            source_type = str(body.get("source_type") or "auto").strip().lower()
            scope = str(body.get("default_scope") or "user")
            account = str(body.get("default_account") or identity.get("account") or identity["profile"])
            host_label = str(body.get("host_label") or "local-host")
            payload = body.get("payload")
            locator = str(body.get("filename") or f"{source_type}-import")

            if payload is None and body.get("source_path"):
                roots = _resolve_scan_roots(identity, body.get("allowed_roots"))
                path = Path(body["source_path"]).expanduser()
                if path.suffix.lower() == ".zip" and source_type in ("auto", "chatgpt", "claude", "gemini"):
                    payload, locator = safe_read_bytes_readonly(path, roots, max_bytes=64 * 1024 * 1024)
                elif path.suffix.lower() not in (".json", ".html", ".htm", ".md", ".txt"):
                    raise PersonalMigrationError("E_UNSUPPORTED", "Unsupported local import document")
                else:
                    payload, _, locator = safe_read_text_readonly(path, roots, max_bytes=4 * 1024 * 1024)

            if payload is None:
                raise PersonalMigrationError("E_BAD_MANIFEST", "Provide payload or source_path to parse")

            if source_type == "quick-memory":
                items = [
                    parse_quick_memory_text(
                        payload if isinstance(payload, str) else str(payload),
                        source_label=locator,
                        scope=scope,
                        account=account,
                    )
                ]
            elif source_type == "grok-bot":
                from adapters.personal_migration.hermes_importers import _memory_item, _safe_mcp_item, _skill_item, extract_markdown_entries
                from adapters.personal_migration.models import slugify_plugin_segment
                text_in = payload if isinstance(payload, str) else __import__("json").dumps(payload)
                bots, _ = parse_grok_bot_export(text_in)
                items = []
                for bot in bots:
                    bname = str(bot.get("name") or "grok-bot")
                    bslug = slugify_plugin_segment(bname)
                    if bot.get("instructions"):
                        items.append(_memory_item(source_client="grok-bot", scope=scope, account=account, name=f"{bslug}-role", entries=extract_markdown_entries(str(bot["instructions"])), source_kind="soul", locator=locator))
                    if bot.get("memories"):
                        items.append(_memory_item(source_client="grok-bot", scope=scope, account=account, name=f"{bslug}-memories", entries=[str(m) for m in bot["memories"] if str(m).strip()], source_kind="memory", locator=locator))
                    if bot.get("user_facts"):
                        items.append(_memory_item(source_client="grok-bot", scope=scope, account=account, name=f"{bslug}-user-facts", entries=[str(m) for m in bot["user_facts"] if str(m).strip()], source_kind="user_fact", locator=locator))
                    for sk in bot.get("skills") or ():
                        if isinstance(sk, Mapping) and sk.get("name"):
                            items.append(_skill_item(source_client="grok-bot", scope=scope, account=account, skill_name=str(sk["name"]), skill_text=str(sk.get("instructions") or sk.get("description") or ""), locator=locator))
                    for app_item in bot.get("apps") or ():
                        if isinstance(app_item, Mapping) and app_item.get("mcp_url"):
                            items.append(_safe_mcp_item(source_client="grok-bot", scope=scope, account=account, name=str(app_item.get("name") or "grok-mcp"), raw_srv={"url": str(app_item["mcp_url"])}, locator=locator))
            else:
                hint = None if source_type == "auto" else source_type
                convs = detect_and_parse_conversation_export(payload, source_hint=hint)
                items = conversations_to_migration_items(convs, scope=scope, account=account, locator=locator)

            sorted_items = tuple(sorted(items, key=lambda it: (it.source_client, it.scope, it.kind, it.name, it.item_id)))
            cov = compute_coverage_summary(sorted_items)
            scan_digest = canonical_json_sha256({"source_type": source_type, "items": [i.to_dict() for i in sorted_items]})
            report = ScanReport(
                scan_id=f"scan-{scan_digest[7:19]}",
                scanned_at=utc_now_iso(),
                host_label=host_label,
                allowed_roots=(),
                items=sorted_items,
                blocked_paths=(),
                coverage=cov,
                scan_digest=scan_digest,
            )
            mgr = _get_manager()
            mgr.record_scan(identity, report)
            return report.to_dict()

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/migration/sync")
    def migration_sync(request):
        def _run(identity):
            body = _require_json_object(request)
            mgr = _get_manager()
            gateway = _get_gateway(required=False)
            agent = normalize_hermes_source(str(body.get("source_type") or ""))
            roots = _resolve_scan_roots(identity, body.get("allowed_roots"))
            source_path = validate_path_within_roots(body.get("source_path") or roots[0], roots)[0]
            dry_run = body.get("dry_run") is not False

            cur_digest = compute_source_digest(agent, source_path, roots)
            prev = mgr.get_sync_manifest(identity).get(agent) or {}
            changed = prev.get("digest") != cur_digest or prev.get("source_root") != str(source_path)
            if not changed:
                return {
                    "contract_version": "v17m-personal-migration/1",
                    "source_type": agent,
                    "changed": False,
                    "digest": cur_digest,
                    "previous_digest": prev.get("digest"),
                }

            items, scanned_digest = scan_hermes_agent_source(
                agent,
                source_path,
                allowed_roots=roots,
                scope=str(body.get("default_scope") or "user"),
                account=str(body.get("default_account") or identity.get("account") or identity["profile"]),
            )
            if scanned_digest != cur_digest:
                raise PersonalMigrationError("E_PLAN_CONFLICT", "Source changed during migration scan")
            sorted_items = tuple(sorted(items, key=lambda it: (it.source_client, it.scope, it.kind, it.name, it.item_id)))
            cov = compute_coverage_summary(sorted_items)
            scan_digest = canonical_json_sha256({"sync": agent, "digest": cur_digest, "items": [i.to_dict() for i in sorted_items]})
            report = ScanReport(
                scan_id=f"scan-{scan_digest[7:19]}",
                scanned_at=utc_now_iso(),
                host_label=str(body.get("host_label") or "local-host"),
                allowed_roots=tuple(str(r) for r in roots),
                items=sorted_items,
                blocked_paths=(),
                coverage=cov,
                scan_digest=scan_digest,
            )
            mgr.record_scan(identity, report)
            plan = plan_migration(
                identity,
                report,
                gateway=gateway,
                existing_routines=mgr.get_existing_routines(identity),
                known_plugin_origins=mgr.get_plugin_origins(identity),
                idempotency_key=body.get("idempotency_key"),
            )
            mgr.record_plan(identity, plan)
            if dry_run or not plan.can_apply:
                return {
                    "source_type": agent,
                    "changed": True,
                    "dry_run": True,
                    "digest": cur_digest,
                    "previous_digest": prev.get("digest"),
                    "plan": plan.to_dict(),
                }
            gw_req = _get_gateway(required=True)
            receipt = apply_migration(
                gw_req,
                identity,
                plan,
                idempotency_key=body.get("idempotency_key"),
                install_approved=body.get("install_approved") is True,
                grant_approved=body.get("grant_approved") is True,
                enable_approved=body.get("enable_approved") is True,
                manager=mgr,
                destination_services={"app_services": app.services, "mimi_memory": app.services.get("mimi_memory")},
            )
            if receipt.ok:
                mgr.update_sync_entry(
                    identity,
                    agent_type=agent,
                    source_root=source_path,
                    source_digest=cur_digest,
                    migration_id=receipt.migration_id,
                )
            return {
                "source_type": agent,
                "changed": True,
                "dry_run": False,
                "digest": cur_digest,
                "previous_digest": prev.get("digest"),
                "receipt": receipt.to_dict(),
            }

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/migration/plan")
    def migration_plan(request):
        def _run(identity):
            body = _require_json_object(request)
            mgr = _get_manager()
            gateway = _get_gateway(required=False)

            raw_scan = body.get("scan_report")
            if isinstance(raw_scan, Mapping):
                scan_source = mgr.resolve_submitted_scan(identity, raw_scan)
            else:
                scan_obj = mgr.get_scan(identity, body.get("scan_id"))
                if scan_obj is None:
                    raise PersonalMigrationError(
                        "E_SCAN_NOT_FOUND",
                        "No scan report found for the current identity",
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
            body = _require_json_object(request)
            gateway = _get_gateway(required=True)
            mgr = _get_manager()

            raw_plan = body.get("plan")
            plan_id = body.get("plan_id") or (raw_plan.get("plan_id") if isinstance(raw_plan, Mapping) else None)
            plan_source = mgr.get_plan(identity, plan_id) if plan_id else None
            if plan_source is None:
                raise PersonalMigrationError("E_PLAN_NOT_FOUND", "No migration plan found for the current identity")
            if raw_plan is not None and raw_plan != plan_source.to_dict():
                raise PersonalMigrationError("E_PLAN_CONFLICT", "Submitted plan differs from the server plan")

            receipt = apply_migration(
                gateway,
                identity,
                plan_source,
                idempotency_key=body.get("idempotency_key"),
                install_approved=body.get("install_approved") is True,
                grant_approved=body.get("grant_approved") is True,
                enable_approved=body.get("enable_approved") is True,
                run_probe=body.get("run_probe") is True,
                credential_refs=body.get("credential_refs") if isinstance(body.get("credential_refs"), Mapping) else None,
                activate_routines=body.get("activate_routines") is True,
                source_quiesced_routines=body.get("source_quiesced_routines") or (),
                rollback_on_failure=True,
                manager=mgr,
                destination_services={"app_services": app.services, "mimi_memory": app.services.get("mimi_memory")},
            )
            return receipt.to_dict()

        return _dispatch(request, _run)

    @app.route("POST", "/api/features/migration/rollback")
    def migration_rollback(request):
        def _run(identity):
            body = _require_json_object(request)
            gateway = _get_gateway(required=True)
            mgr = _get_manager()

            target = body.get("migration_id") or body.get("receipt")
            if not target:
                raise PersonalMigrationError(
                    "E_BAD_MANIFEST",
                    "Specify migration_id or receipt to roll back",
                )
            rb = rollback_migration(
                gateway,
                identity,
                target,
                manager=mgr,
                destination_services={"app_services": app.services, "mimi_memory": app.services.get("mimi_memory")},
            )
            if rb.errors:
                raise ApiError(409, "E_ROLLBACK_FAILED", "Migration rollback is incomplete", rb.to_dict())
            return rb.to_dict()

        return _dispatch(request, _run)

    @app.route("GET", "/api/features/migration/memories/search")
    def migration_memories_search(request):
        query = _first_query(request.query, "q", "") or ""
        layer = _first_query(request.query, "layer")

        def _run(identity):
            mgr = _get_manager()
            return mgr.search_memories(
                identity,
                query=query,
                layer=layer,
                mimi_memory=app.services.get("mimi_memory"),
            )

        return _dispatch(request, _run)

    @app.route("GET", "/api/features/migration/destinations")
    def migration_destinations(request):
        def _run(identity):
            mgr = _get_manager()
            gateway = _get_gateway(required=False)
            return mgr.list_destinations(identity, gateway=gateway)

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
