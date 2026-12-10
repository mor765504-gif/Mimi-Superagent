"""UI26 feature boundary for Settings IA, Model Providers, Model Roles, and Execution Environments."""
from __future__ import annotations

from collections.abc import Mapping
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from .catalog import CodexAuthInspector, SETTINGS_IA_SECTIONS
from .environments_store import EnvironmentsStore, EnvironmentsStoreError
from .providers_store import ProvidersStore, ProvidersStoreError


def _import_server_primitives():
    try:
        from server.shared.transport import ApiError
        return ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return ApiError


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
        raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
    return dict(body)


def _infer_state_root(app) -> Path | None:
    explicit = app.services.get("v18_state_root") or app.services.get("state_root")
    if explicit:
        root = Path(explicit).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        return root
    official = app.services.get("official_services")
    if official is not None and hasattr(official, "state_root"):
        return Path(official.state_root).resolve()
    cloud = app.services.get("cloud_onboarding")
    if cloud is not None and hasattr(cloud, "state_path"):
        return Path(cloud.state_path).resolve().parent
    auth = app.services.get("account_auth")
    if auth is not None and hasattr(auth, "_db_path"):
        return Path(auth._db_path).resolve().parent
    if not app.fixture:
        root = Path(tempfile.mkdtemp(prefix="mimi-v18-providers-env-")).resolve()
        os.chmod(root, 0o700)
        app.services["v18_state_root"] = root
        return root
    return None


def _read_mimi_account_identity(app, request) -> dict[str, Any]:
    """Read optional Mimi official account status without requiring it for BYOK/Cloud PC."""
    auth_svc = app.services.get("account_auth")
    headers = getattr(request, "headers", None) or {}
    auth_hdr = headers.get("Authorization") or headers.get("authorization") or ""
    token = None
    if isinstance(auth_hdr, str) and auth_hdr.startswith("Bearer "):
        cand = auth_hdr[7:].strip()
        if cand and not cand.startswith("mimi_rt_"):
            token = cand
    if auth_svc is not None and token:
        try:
            sess, acct = auth_svc.verify_session_token(token)
            return {
                "signed_in": True,
                "required_for_local_or_byok": False,
                "account_id": acct.account_id,
                "display_name": acct.display_name,
                "session_id": sess.session_id,
            }
        except Exception:
            pass
    return {
        "signed_in": False,
        "required_for_local_or_byok": False,
        "account_id": None,
        "display_name": None,
        "session_id": None,
    }


def register(app):
    """Register `/api/features/providers/*`, `/api/features/model_roles/*`, `/api/features/environments/*`, `/api/features/settings_ia/*`."""
    ApiError = _import_server_primitives()
    init_lock = threading.RLock()

    def _authenticate_host(request) -> str:
        if request.fixture:
            return str(request.auth.get("principal") or "fixture-owner")
        auth = request.auth
        if (
            not isinstance(auth, dict)
            or auth.get("authenticated") is not True
            or not isinstance(auth.get("principal"), str)
            or not auth["principal"].strip()
        ):
            raise ApiError(401, "AUTH_REQUIRED", "Trusted host identity is required")
        return auth["principal"].strip()

    def _resolve_stores() -> tuple[ProvidersStore, EnvironmentsStore]:
        with init_lock:
            services = app.services
            state_root = _infer_state_root(app)

            p_store = services.get("providers_store")
            if not isinstance(p_store, ProvidersStore):
                if state_root is None:
                    raise ApiError(503, "FEATURE_UNAVAILABLE", "providers_store is not configured")
                codex_inspector = services.get("codex_inspector")
                if not isinstance(codex_inspector, CodexAuthInspector):
                    codex_path = services.get("codex_auth_path")
                    codex_inspector = CodexAuthInspector(auth_path=Path(codex_path) if codex_path else None)
                p_store = ProvidersStore(
                    state_root,
                    codex_inspector=codex_inspector,
                    hermes_home=Path(services["hermes_home"]) if services.get("hermes_home") else None,
                    http_probe=services.get("providers_http_probe"),
                    http_post=services.get("providers_http_post"),
                )
                services["providers_store"] = p_store

            e_store = services.get("environments_store")
            if not isinstance(e_store, EnvironmentsStore):
                if state_root is None:
                    raise ApiError(503, "FEATURE_UNAVAILABLE", "environments_store is not configured")
                e_store = EnvironmentsStore(
                    state_root,
                    cloud_manager=services.get("cloud_onboarding"),
                    ssh_runner=services.get("cloud_ssh_runner"),
                    mac_probe_runner=services.get("mac_probe_runner"),
                    desktop_input_handler=services.get("desktop_input_handler"),
                )
                services["environments_store"] = e_store

            return p_store, e_store

    def _build_identities_snapshot(request, p_store: ProvidersStore, e_store: EnvironmentsStore) -> dict[str, Any]:
        mimi_account = _read_mimi_account_identity(app, request)
        prov_state = p_store.list_catalog_and_state()
        env_state = e_store.list_state()
        return {
            "decoupled": True,
            "mimi_account": mimi_account,
            "model_providers": {
                "connected_count": len(prov_state["connected_providers"]),
                "connected_ids": [p["provider_id"] for p in prov_state["connected_providers"]],
                "codex_detected": bool(prov_state["codex_auth"].get("detected")),
                "codex_ready": bool(prov_state["codex_auth"].get("ready")),
            },
            "execution_environments": {
                "active_environment_id": env_state["active_environment_id"],
                "local_ready": bool(env_state.get("local_environment")),
                "cloud_pc_count": len(env_state["cloud_environments"]),
                "paired_device_count": len(env_state["paired_devices"]),
            },
        }

    def _read_pi_sdk_status() -> dict[str, Any]:
        google_configured = bool(
            os.environ.get("MIMI_GOOGLE_CLIENT_ID", "").strip()
            and os.environ.get("MIMI_GOOGLE_CLIENT_SECRET", "").strip()
        )
        google_status = "configured" if google_configured else "reserved_awaiting_oauth_approval"
        cached = (app.services.get("mimi_harness_info") or {}).get("pi_sdk")
        if isinstance(cached, dict):
            return {
                **cached,
                "google_ai_ultra_configured": google_configured,
                "google_ai_ultra_status": google_status,
            }
        try:
            from runtime.mimi_harness.providers import PiAiSdkTransport
            info = dict(PiAiSdkTransport().inspect())
            info.setdefault("available", True)
        except Exception as exc:
            info = {"available": False, "reason": str(exc)}
        info["google_ai_ultra_configured"] = google_configured
        info["google_ai_ultra_status"] = google_status
        return info

    # --- Settings IA & Cross-Client Sync ---

    @app.route("GET", "/api/features/settings_ia")
    def get_settings_ia(request):
        _authenticate_host(request)
        p_store, e_store = _resolve_stores()
        prov_state = p_store.list_catalog_and_state()
        prov_state["pi_sdk"] = _read_pi_sdk_status()
        roles_state = p_store.get_model_roles()
        env_state = e_store.list_state()
        sync_state = e_store.get_sync_state()
        identities = _build_identities_snapshot(request, p_store, e_store)
        usage_ledger = app.services.get("usage_ledger")
        payload = {
            "variant": "A",
            "sections": list(SETTINGS_IA_SECTIONS),
            "personalization_slot": {
                "section_id": "appearance",
                "slot_id": "personalization",
                "zh_label": "个性化与导入迁移",
                "en_label": "Personalization & Import",
                "mount_attr": "data-settings-slot=\"personalization\"",
            },
            "identities": identities,
            "providers": prov_state,
            "model_roles": roles_state,
            "environments": env_state,
            "sync": sync_state,
        }
        if usage_ledger is not None:
            payload["usage_stats"] = usage_ledger.aggregate_stats()
        return payload

    def _resolve_usage_ledger():
        ledger = app.services.get("usage_ledger")
        if ledger is not None:
            return ledger
        state_root = _infer_state_root(app)
        if state_root is None:
            return None
        from runtime.mimi_harness.metering import UniversalUsageLedger
        ledger = UniversalUsageLedger(state_root / "usage_ledger.sqlite3")
        app.services["usage_ledger"] = ledger
        return ledger

    @app.route("GET", "/api/features/usage/stats")
    def get_usage_stats(request):
        _authenticate_host(request)
        inc_raw = (_first_query(request.query, "include_external", "true") or "true").lower()
        include_external = inc_raw not in ("0", "false", "no")
        ledger = _resolve_usage_ledger()
        if ledger is None:
            from runtime.mimi_harness.metering import UniversalUsageLedger
            tmp = UniversalUsageLedger(":memory:")
            try:
                return tmp.aggregate_stats(include_external=include_external)
            finally:
                tmp.close()
        return ledger.aggregate_stats(include_external=include_external)

    @app.route("POST", "/api/features/usage/import")
    def post_usage_import(request):
        _authenticate_host(request)
        body = _require_json_object(request, ApiError)
        source_tool = str(body.get("source_tool") or "").strip().lower()
        records = body.get("records")
        if not isinstance(records, list):
            raise ApiError(400, "INVALID_INPUT", "records must be a JSON array")
        ledger = _resolve_usage_ledger()
        if ledger is None:
            raise ApiError(503, "USAGE_LEDGER_UNAVAILABLE", "Usage ledger unavailable in fixture mode")
        try:
            res = ledger.import_external_cli_records(source_tool, records)
            return {"ok": True, **res, "stats": ledger.aggregate_stats()}
        except ValueError as exc:
            raise ApiError(400, "INVALID_INPUT", str(exc)) from None

    @app.route("GET", "/api/features/settings_ia/identities")
    def get_identities(request):
        _authenticate_host(request)
        p_store, e_store = _resolve_stores()
        return _build_identities_snapshot(request, p_store, e_store)

    @app.route("GET", "/api/features/settings_ia/sync")
    def get_sync(request):
        _authenticate_host(request)
        p_store, e_store = _resolve_stores()
        return {
            "sync": e_store.get_sync_state(),
            "model_roles": p_store.get_model_roles(),
            "active_environment": e_store.get_environment(e_store.get_sync_state()["active_environment_id"]),
        }

    @app.route("POST", "/api/features/settings_ia/sync")
    def post_sync(request):
        _authenticate_host(request)
        p_store, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            sync_state = e_store.update_sync_state(body)
            if isinstance(body.get("model_roles"), Mapping):
                p_store.update_model_roles(
                    body["model_roles"],
                    expected_version=body.get("roles_expected_version"),
                )
            return {
                "ok": True,
                "sync": sync_state,
                "model_roles": p_store.get_model_roles(),
            }
        except (EnvironmentsStoreError, ProvidersStoreError) as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    # --- Model Providers Center ---

    @app.route("GET", "/api/features/providers")
    def list_providers(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        probe_cli = (_first_query(request.query, "probe_cli", "0") or "0").lower() in ("1", "true")
        payload = p_store.list_catalog_and_state(probe_codex_cli=probe_cli)
        payload["pi_sdk"] = _read_pi_sdk_status()
        return payload

    @app.route("POST", "/api/features/providers/connect")
    def connect_provider(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            prov = p_store.connect_provider(body)
            return {"ok": True, "provider": prov, "catalog": p_store.list_catalog_and_state()}
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/providers/codex/reuse")
    def reuse_codex(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            prov = p_store.reuse_codex_auth(
                model_id=body.get("model_id"),
                reasoning_effort=body.get("reasoning_effort"),
                probe_cli=bool(body.get("probe_cli", False)),
            )
            return {"ok": True, "provider": prov, "catalog": p_store.list_catalog_and_state()}
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/providers/<provider_id>/probe")
    def probe_provider(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        try:
            probe = p_store.probe_provider(request.params["provider_id"])
            return {"ok": probe.get("ok", False), "probe": probe, "catalog": p_store.list_catalog_and_state()}
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("DELETE", "/api/features/providers/<provider_id>")
    def delete_provider(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        try:
            res = p_store.disconnect_provider(request.params["provider_id"])
            return {**res, "catalog": p_store.list_catalog_and_state()}
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/providers/<provider_id>/disconnect")
    def disconnect_provider(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        try:
            res = p_store.disconnect_provider(request.params["provider_id"])
            return {**res, "catalog": p_store.list_catalog_and_state()}
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    # --- Model Roles & Inference Router ---

    @app.route("GET", "/api/features/model_roles")
    def get_roles(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        return p_store.get_model_roles()

    @app.route("PATCH", "/api/features/model_roles")
    def patch_roles(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        body = _require_json_object(request, ApiError)
        changes = body.get("roles") if isinstance(body.get("roles"), Mapping) else body
        expected_version = body.get("expected_version") if isinstance(body.get("roles"), Mapping) else None
        try:
            return p_store.update_model_roles(changes, expected_version=expected_version)
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/model_roles/resolve")
    def resolve_role_route(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        body = _require_json_object(request, ApiError)
        role_id = str(body.get("role_id") or "coordinator")
        allow_fallback = bool(body.get("allow_fallback", True))
        try:
            return p_store.resolve_route(role_id, allow_fallback=allow_fallback)
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/model_roles/test-route")
    def test_role_route(request):
        _authenticate_host(request)
        p_store, _ = _resolve_stores()
        body = _require_json_object(request, ApiError)
        role_id = str(body.get("role_id") or "coordinator")
        prompt = str(body.get("prompt") or "ping")
        allow_fallback = bool(body.get("allow_fallback", True))
        try:
            return p_store.dispatch_test_completion(role_id, prompt, allow_fallback=allow_fallback)
        except ProvidersStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    # --- Execution Environments / Cloud PC / Remote Desktop / Continuity ---

    @app.route("GET", "/api/features/environments")
    def list_environments(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        return e_store.list_state()

    @app.route("POST", "/api/features/environments/active")
    def set_active_environment(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        env_id = str(body.get("env_id") or "").strip()
        try:
            return e_store.set_active_environment(env_id)
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/local/probe")
    def probe_local_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            env = e_store.probe_local()
            return {"ok": True, "environment": env}
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/import")
    def import_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            env = e_store.import_cloud_pc(body)
            return 201, {"ok": True, "environment": env}
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/<env_id>/probe")
    def probe_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            env = e_store.probe_cloud_pc(
                request.params["env_id"],
                observed_host_key_sha256=body.get("observed_host_key_sha256"),
                attestation_report_verified=body.get("attestation_report_verified"),
            )
            return {"ok": True, "environment": env}
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/<env_id>/install")
    def install_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            env = e_store.install_cloud_pc(request.params["env_id"], payload=body)
            return {"ok": True, "environment": env}
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/<env_id>/start")
    def start_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return {"ok": True, "environment": e_store.start_cloud_pc(request.params["env_id"])}
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/<env_id>/stop")
    def stop_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return {"ok": True, "environment": e_store.stop_cloud_pc(request.params["env_id"])}
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/<env_id>/pair")
    def pair_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            return {"ok": True, "environment": e_store.pair_cloud_pc(request.params["env_id"], payload=body)}
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/<env_id>/rollback")
    def rollback_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return e_store.rollback_cloud_pc(request.params["env_id"])
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("DELETE", "/api/features/environments/cloud/<env_id>")
    def delete_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return e_store.remove_cloud_pc(request.params["env_id"])
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/cloud/<env_id>/remove")
    def remove_cloud_env(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return e_store.remove_cloud_pc(request.params["env_id"])
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/devices/<device_id>/revoke")
    def revoke_env_device(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            return e_store.revoke_paired_device(
                request.params["device_id"],
                reason=str(body.get("reason") or "user_revoked"),
            )
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    # --- Remote Desktop Viewport + Frame & Input Readback ---

    @app.route("GET", "/api/features/environments/<env_id>/desktop")
    def get_env_desktop(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return e_store.get_desktop(request.params["env_id"])
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/<env_id>/desktop/frame")
    def post_env_desktop_frame(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            return e_store.push_desktop_frame(request.params["env_id"], body)
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/<env_id>/desktop/input")
    def post_env_desktop_input(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            return e_store.send_desktop_input(request.params["env_id"], body)
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    # --- Reconnectable Background Runs ---

    @app.route("POST", "/api/features/environments/<env_id>/runs")
    def start_env_run(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            return 201, e_store.start_run(request.params["env_id"], body)
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("GET", "/api/features/environments/<env_id>/runs/<run_id>")
    def get_env_run(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        since_raw = _first_query(request.query, "since_seq", "0") or "0"
        try:
            since_seq = int(since_raw)
        except ValueError:
            raise ApiError(400, "INVALID_INPUT", "since_seq must be an integer") from None
        try:
            return e_store.get_run(request.params["env_id"], request.params["run_id"], since_seq=since_seq)
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/<env_id>/runs/<run_id>/event")
    def post_env_run_event(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        try:
            return e_store.append_run_event(
                request.params["env_id"],
                request.params["run_id"],
                kind=str(body.get("kind") or "progress"),
                message=str(body.get("message") or ""),
            )
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/<env_id>/runs/<run_id>/disconnect")
    def disconnect_env_run(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return e_store.disconnect_client(request.params["env_id"], request.params["run_id"])
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/<env_id>/runs/<run_id>/reconnect")
    def reconnect_env_run(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        body = _require_json_object(request, ApiError)
        since_seq = int(body.get("since_seq") or 0)
        try:
            return e_store.reconnect_client(
                request.params["env_id"],
                request.params["run_id"],
                client_session_id=body.get("client_session_id"),
                since_seq=since_seq,
            )
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None

    @app.route("POST", "/api/features/environments/<env_id>/runs/<run_id>/stop")
    def stop_env_run(request):
        _authenticate_host(request)
        _, e_store = _resolve_stores()
        try:
            return e_store.stop_run(request.params["env_id"], request.params["run_id"])
        except EnvironmentsStoreError as exc:
            raise ApiError(exc.status, exc.code, str(exc), exc.details or None) from None
