"""UI26 feature boundary for VNext18 TUF-verified OTA updater (`/api/features/ota/*`)."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any
from urllib.parse import urlsplit

from deploy.mimi_cli.ota_client import (
    OtaClient,
    OtaClientError,
    OtaCompatibilityError,
    OtaConcurrencyError,
    OtaDiskSpaceError,
    OtaHealthCheckError,
    OtaMigrationError,
    OtaPlatformComplianceError,
    _atomic_symlink,
    _atomic_write_bytes,
    enforce_platform_ota_guard,
)
from deploy.mimi_cli.ota_tuf import (
    VALID_CHANNELS,
    TufError,
    canonical_json,
    format_utc_timestamp,
)


def _import_server_primitives():
    try:
        from server.shared.transport import ApiError
        return ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return ApiError


def _require_json_object(request, ApiError) -> dict[str, Any]:
    body = request.json
    if body is None:
        return {}
    if not isinstance(body, Mapping):
        raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object")
    return dict(body)


def _validate_mirror_url(raw: str, ApiError) -> str:
    if not isinstance(raw, str) or not raw.strip() or any(c.isspace() for c in raw.strip()):
        raise ApiError(400, "INVALID_OTA_CONFIG", "Mirror URL must be a non-empty URL without whitespace")
    clean = raw.strip().rstrip("/")
    parsed = urlsplit(clean)
    if parsed.scheme.lower() not in ("http", "https", "file"):
        raise ApiError(400, "INVALID_OTA_CONFIG", f"Unsupported OTA mirror scheme: {parsed.scheme!r}")
    if parsed.scheme.lower() in ("http", "https") and not parsed.netloc:
        raise ApiError(400, "INVALID_OTA_CONFIG", "HTTP/HTTPS mirror URL requires host")
    return clean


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
    if not app.fixture:
        root = Path(tempfile.mkdtemp(prefix="mimi-v18-ota-")).resolve()
        os.chmod(root, 0o700)
        app.services["v18_state_root"] = root
        return root
    return None


def register(app):
    """Register `/api/features/ota/*` routes on a UI26 `App` instance."""
    ApiError = _import_server_primitives()
    init_lock = threading.RLock()

    def _authenticate(request) -> str:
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

    def _resolve_client() -> OtaClient:
        with init_lock:
            client = app.services.get("ota_client")
            if client is not None:
                return client
            state_root = _infer_state_root(app)
            if state_root is None:
                raise ApiError(503, "FEATURE_UNAVAILABLE", "ota_client service is not configured")
            repo_urls = app.services.get("ota_repo_urls") or ["http://127.0.0.1:0"]
            client = OtaClient(
                install_root=state_root / "ota",
                repo_urls=repo_urls,
            )
            app.services["ota_client"] = client
            return client

    def _map_ota_error(exc: Exception) -> ApiError:
        if isinstance(exc, OtaPlatformComplianceError):
            return ApiError(403, exc.code, str(exc))
        if isinstance(exc, OtaConcurrencyError):
            return ApiError(409, exc.code, str(exc))
        if isinstance(exc, OtaDiskSpaceError):
            return ApiError(507, exc.code, str(exc))
        if isinstance(exc, (OtaCompatibilityError, OtaMigrationError, OtaHealthCheckError)):
            return ApiError(422, exc.code, str(exc))
        if isinstance(exc, TufError):
            return ApiError(422, exc.code, str(exc))
        if isinstance(exc, OtaClientError):
            if exc.code in ("repo_fetch_failed", "target_download_failed"):
                return ApiError(502, exc.code, str(exc))
            return ApiError(400, exc.code, str(exc))
        return ApiError(500, "OTA_FAILED", str(exc))

    def _read_history(client: OtaClient) -> list[dict[str, Any]]:
        if not client.history_path.is_file():
            return []
        items: list[dict[str, Any]] = []
        for line in client.history_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return items

    def _read_pending(client: OtaClient) -> dict[str, Any] | None:
        pending_path = client.tuf_dir / "pending_candidate.json"
        if not pending_path.is_file():
            return None
        try:
            return json.loads(pending_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _write_pending(client: OtaClient, candidate_dict: dict[str, Any] | None) -> None:
        pending_path = client.tuf_dir / "pending_candidate.json"
        if candidate_dict is None:
            pending_path.unlink(missing_ok=True)
        else:
            _atomic_write_bytes(pending_path, canonical_json(candidate_dict), mode=0o644)

    @app.route("GET", "/api/features/ota/status")
    def status(request):
        _authenticate(request)
        client = _resolve_client()
        try:
            cur_ver: str | None = client.current_version()
        except OtaClientError:
            cur_ver = None

        lkg = None
        if client.lkg_path.is_file():
            try:
                lkg = json.loads(client.lkg_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                lkg = None

        is_ios = client.platform == "ios"
        return {
            "platform": client.platform,
            "arch": client.arch,
            "self_ota_allowed": not is_ios,
            "platform_guard": "APP_STORE_TESTFLIGHT_MANAGED" if is_ios else None,
            "current_version": cur_ver,
            "bootstrapped": cur_ver is not None,
            "channel": client.channel,
            "auto_update": client.auto_update_enabled,
            "repo_urls": list(client.repo_urls),
            "proxy_url": client.proxy_url,
            "instance_id": client.instance_id,
            "pending_update": _read_pending(client),
            "lkg": lkg,
            "history": _read_history(client),
        }

    @app.route("POST", "/api/features/ota/check")
    def check(request):
        _authenticate(request)
        client = _resolve_client()
        body = _require_json_object(request, ApiError)
        try:
            candidate = client.check_for_update(
                allow_downgrade=bool(body.get("allow_downgrade", False)),
            )
        except (OtaClientError, TufError) as exc:
            raise _map_ota_error(exc) from None

        if candidate is None:
            _write_pending(client, None)
            return {
                "update_available": False,
                "candidate": None,
                "current_version": client.current_version(),
            }

        cand_payload = {
            "target_name": candidate.target_name,
            "version": candidate.custom["version"],
            "eligibility_reason": candidate.eligibility_reason,
            "custom": dict(candidate.custom),
        }
        _write_pending(client, cand_payload)
        return {
            "update_available": True,
            "candidate": cand_payload,
            "current_version": client.current_version(),
        }

    @app.route("POST", "/api/features/ota/install")
    def install(request):
        _authenticate(request)
        client = _resolve_client()
        body = _require_json_object(request, ApiError)
        manual = bool(body.get("manual", True))
        try:
            result = client.apply_update(manual=manual)
        except (OtaClientError, TufError) as exc:
            raise _map_ota_error(exc) from None
        _write_pending(client, None)
        return result

    @app.route("POST", "/api/features/ota/rollback")
    def rollback(request):
        _authenticate(request)
        client = _resolve_client()
        try:
            enforce_platform_ota_guard(client.platform)
            interrupted = client.recover_interrupted_update()
            if interrupted is not None:
                _write_pending(client, None)
                return interrupted

            with client._update_lock():
                if not client.previous_link.is_symlink():
                    raise ApiError(409, "NO_ROLLBACK_TARGET", "No previous local LKG installation available")
                prev_dir = client.previous_link.resolve()
                manifest_path = prev_dir / "manifest.json"
                if not prev_dir.is_dir() or not manifest_path.is_file():
                    raise ApiError(409, "INVALID_ROLLBACK_TARGET", "Previous release directory or manifest missing")

                prev_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                prev_ver = str(prev_manifest["version"])
                cur_ver = client.current_version()

                live_schema, _ = client.store.schema_info()
                prev_schema = int(prev_manifest.get("db_schema_version", 1))
                if prev_schema < live_schema:
                    backups = sorted(
                        client.backups_dir.glob(f"{prev_ver}-to-{cur_ver}-*.sqlite3"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )
                    if not backups:
                        raise OtaMigrationError(
                            "irreversible_schema_downgrade_refused",
                            f"no DB backup available to revert schema {live_schema} -> {prev_schema}",
                        )
                    client.store.restore_from(backups[0])

                _atomic_symlink(prev_dir, client.current_link)
                client.store.set_dispatch_mode("active")
                now_ts = format_utc_timestamp(datetime.now(timezone.utc))
                new_lkg = {
                    "version": prev_ver,
                    "release_path": str(prev_dir),
                    "db_schema_version": prev_schema,
                    "migration_id": str(prev_manifest.get("migration_id", "rollback")),
                    "rolled_back_at": now_ts,
                }
                _atomic_write_bytes(client.lkg_path, canonical_json(new_lkg), mode=0o644)
                client._record_history(
                    {
                        "event": "manual_rollback",
                        "from_version": cur_ver,
                        "restored_version": prev_ver,
                        "timestamp": now_ts,
                    }
                )
                _write_pending(client, None)
                return {
                    "status": "rolled_back",
                    "from_version": cur_ver,
                    "active_version": prev_ver,
                    "release_path": str(prev_dir),
                }
        except ApiError:
            raise
        except (OtaClientError, TufError) as exc:
            raise _map_ota_error(exc) from None

    @app.route("PATCH", "/api/features/ota/config")
    def update_config(request):
        _authenticate(request)
        client = _resolve_client()
        body = _require_json_object(request, ApiError)

        cfg = client._load_config()
        if "auto_update" in body:
            val = body["auto_update"]
            if type(val) is not bool:
                raise ApiError(400, "INVALID_OTA_CONFIG", "auto_update must be a boolean")
            client.set_auto_update(val)
            cfg["auto_update"] = val

        if "channel" in body:
            channel = body["channel"]
            if not isinstance(channel, str) or channel not in VALID_CHANNELS:
                raise ApiError(400, "INVALID_OTA_CONFIG", f"channel must be one of {VALID_CHANNELS}")
            client.channel = channel
            cfg["channel"] = channel

        if "repo_urls" in body:
            urls = body["repo_urls"]
            if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
                raise ApiError(400, "INVALID_OTA_CONFIG", "repo_urls must be a non-empty list of URLs")
            cleaned = [_validate_mirror_url(u, ApiError) for u in urls]
            client.repo_urls = cleaned
            cfg["repo_urls"] = cleaned
        elif "mirror_url" in body:
            mirror = body["mirror_url"]
            if not isinstance(mirror, str):
                raise ApiError(400, "INVALID_OTA_CONFIG", "mirror_url must be a URL string")
            cleaned = [_validate_mirror_url(mirror, ApiError)]
            client.repo_urls = cleaned
            cfg["repo_urls"] = cleaned

        if "proxy_url" in body:
            proxy = body["proxy_url"]
            if proxy is not None:
                if not isinstance(proxy, str):
                    raise ApiError(400, "INVALID_OTA_CONFIG", "proxy_url must be a URL string or null")
                proxy = _validate_mirror_url(proxy, ApiError)
            client.proxy_url = proxy
            cfg["proxy_url"] = proxy

        _atomic_write_bytes(client.config_path, canonical_json(cfg), mode=0o600)
        return {
            "auto_update": client.auto_update_enabled,
            "channel": client.channel,
            "repo_urls": list(client.repo_urls),
            "proxy_url": client.proxy_url,
        }
