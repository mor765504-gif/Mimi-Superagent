"""UI26 feature boundary for VNext18 Early Access waitlist, admin review, and static website."""
from __future__ import annotations

from collections.abc import Mapping
import hmac
import mimetypes
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any

from deploy.mimi_cli.early_access import (
    AppleDeveloperConfig,
    EarlyAccessError,
    EarlyAccessService,
    GitHubOAuthConfig,
)

_SPA_ROUTE_SLUGS: frozenset[str] = frozenset(
    {
        "",
        "index.html",
        "mimi",
        "download",
        "early-access",
        "docs",
        "privacy",
        "status",
        "admin",
    }
)

_STATIC_ALLOWLIST: frozenset[str] = frozenset(
    {
        "index.html",
        "config.js",
        "i18n.js",
        "styles.css",
        "app.js",
    }
)


def _import_server_primitives(app=None):
    app_mod = sys.modules.get(app.__class__.__module__) if app is not None else None
    Response = getattr(app_mod, "Response", None) if app_mod is not None else None
    if Response is None:
        try:
            from server.app import Response
        except ImportError:
            from frontend.server.app import Response
    try:
        from server.shared.transport import ApiError
        return Response, ApiError
    except ImportError:
        from frontend.server.shared.transport import ApiError
        return Response, ApiError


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


def _infer_state_root(app) -> Path:
    explicit = app.services.get("v18_state_root") or app.services.get("state_root")
    if explicit:
        root = Path(explicit).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        return root
    root = Path(tempfile.mkdtemp(prefix="mimi-v18-early-access-")).resolve()
    os.chmod(root, 0o700)
    app.services["v18_state_root"] = root
    return root


def _resolve_website_dir(app) -> Path:
    explicit = app.services.get("early_access_website_dir")
    if explicit:
        return Path(explicit).expanduser().resolve()
    return (Path(__file__).resolve().parents[3] / "website").resolve()


def _content_type_for(filename: str) -> str:
    if filename.endswith(".js"):
        return "application/javascript; charset=utf-8"
    if filename.endswith(".css"):
        return "text/css; charset=utf-8"
    if filename.endswith(".html"):
        return "text/html; charset=utf-8"
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def serve_website_asset(
    website_dir: Path,
    asset: str = "index.html",
    *,
    inject_base: bool = False,
    base_href: str = "/api/features/early_access/site/",
) -> tuple[bytes, str]:
    """Read a validated static asset or SPA shell from `frontend/website/`."""
    _, ApiError = _import_server_primitives()
    clean = str(asset or "").strip()
    if (
        ".." in clean
        or "/" in clean
        or "\\" in clean
        or clean.startswith(".")
        or "\x00" in clean
    ):
        raise ApiError(404, "NOT_FOUND", "Website asset not found")

    if clean in _SPA_ROUTE_SLUGS:
        target_name = "index.html"
    elif clean in _STATIC_ALLOWLIST:
        target_name = clean
    else:
        raise ApiError(404, "NOT_FOUND", "Website asset not found")

    root = Path(website_dir).resolve()
    target = (root / target_name).resolve()
    if target.parent != root or target.is_symlink() or not target.is_file():
        raise ApiError(404, "NOT_FOUND", "Website asset not found")

    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            data = fh.read()
    except OSError:
        raise ApiError(404, "NOT_FOUND", "Website asset not found") from None

    if target_name == "index.html" and inject_base:
        html = data.decode("utf-8")
        if "<base " not in html.lower() and "<head>" in html:
            html = html.replace("<head>", f'<head>\n  <base href="{base_href}">', 1)
            data = html.encode("utf-8")

    return data, _content_type_for(target_name)


def register(app):
    """Register `/api/features/early_access/*` routes on a UI26 `App` instance."""
    Response, ApiError = _import_server_primitives(app)
    init_lock = threading.RLock()

    def _authenticate(request) -> str:
        if request.fixture:
            return str((request.auth or {}).get("principal") or "fixture-owner")
        auth = request.auth
        if (
            not isinstance(auth, Mapping)
            or auth.get("authenticated") is not True
            or not isinstance(auth.get("principal"), str)
            or not auth["principal"].strip()
        ):
            raise ApiError(401, "AUTH_REQUIRED", "Trusted host identity is required")
        return auth["principal"].strip()

    def _is_admin(request, principal: str) -> bool:
        configured_token = (
            app.services.get("early_access_admin_token")
            or os.environ.get("MIMI_EARLY_ACCESS_ADMIN_TOKEN")
            or ""
        ).strip()
        headers = request.headers or {}
        provided_token = str(
            headers.get("X-Early-Access-Admin-Token")
            or headers.get("x-early-access-admin-token")
            or ""
        ).strip()

        admins_cfg = app.services.get("early_access_admins")
        if admins_cfg is None:
            env_admins = os.environ.get("MIMI_EARLY_ACCESS_ADMINS", "").strip()
            admins_set = {a.strip() for a in env_admins.split(",") if a.strip()} if env_admins else None
        else:
            admins_set = {str(a).strip() for a in admins_cfg if str(a).strip()}

        if configured_token and provided_token and hmac.compare_digest(provided_token, configured_token):
            return True
        if admins_set is not None:
            return principal in admins_set
        if configured_token:
            return False
        return True

    def _require_admin(request) -> str:
        principal = _authenticate(request)
        if not _is_admin(request, principal):
            raise ApiError(403, "ADMIN_REQUIRED", "Early-access admin authorization required")
        return principal

    def _resolve_service() -> EarlyAccessService:
        with init_lock:
            existing = app.services.get("early_access")
            if isinstance(existing, EarlyAccessService):
                return existing
            state_root = _infer_state_root(app)
            apple_cfg = app.services.get("apple_developer_config")
            if not isinstance(apple_cfg, AppleDeveloperConfig):
                apple_cfg = None
            oauth_cfg = app.services.get("github_oauth_config")
            if not isinstance(oauth_cfg, GitHubOAuthConfig):
                oauth_cfg = None
            svc = EarlyAccessService(
                db_path=state_root / "early_access.sqlite3",
                site_base_url=app.services.get("site_base_url"),
                apple_config=apple_cfg,
                oauth_config=oauth_cfg,
            )
            app.services["early_access"] = svc
            return svc

    def _map_error(exc: EarlyAccessError) -> Exception:
        return ApiError(exc.status_code, exc.code, str(exc), exc.details or None)

    @app.route("GET", "/api/features/early_access/config")
    def get_config(request):
        _authenticate(request)
        svc = _resolve_service()
        cfg = svc.get_public_config()
        cfg["metrics"] = svc.get_metrics()
        return cfg

    @app.route("POST", "/api/features/early_access/apply")
    def apply_early_access(request):
        _authenticate(request)
        body = _require_json_object(request, ApiError)
        svc = _resolve_service()
        source_ip = str(getattr(request, "remote_addr", "127.0.0.1") or "127.0.0.1")
        try:
            res = svc.apply(
                github_id=body.get("github_id"),
                github_login=body.get("github_login"),
                github_created_at=body.get("github_created_at"),
                testflight_email=body.get("testflight_email"),
                email_verified=bool(body.get("email_verified") is True),
                device_model=body.get("device_model") or body.get("device"),
                os_version=body.get("os_version"),
                platform=body.get("platform", "ios"),
                starred_repo=bool(body.get("starred_repo") is True),
                source_ip=source_ip,
            )
            return {"ok": True, **res}
        except EarlyAccessError as exc:
            raise _map_error(exc) from None

    @app.route("GET", "/api/features/early_access/status")
    def get_status(request):
        principal = _authenticate(request)
        svc = _resolve_service()
        github_id = _first_query(request.query, "github_id")
        application_id = _first_query(request.query, "application_id")
        include_raw = (_first_query(request.query, "include_applications", "0") or "0").strip().lower()
        include_apps = include_raw in ("1", "true", "yes")
        status_filter = _first_query(request.query, "status")
        if include_apps and not _is_admin(request, principal):
            raise ApiError(403, "ADMIN_REQUIRED", "Admin authorization required to list all applications")
        try:
            return svc.get_status(
                github_id=github_id,
                application_id=application_id,
                include_applications=include_apps,
                status_filter=status_filter,
            )
        except EarlyAccessError as exc:
            raise _map_error(exc) from None

    @app.route("POST", "/api/features/early_access/review")
    def review_application(request):
        admin_principal = _require_admin(request)
        body = _require_json_object(request, ApiError)
        svc = _resolve_service()
        try:
            updated = svc.review_application(
                github_id=body.get("github_id"),
                application_id=body.get("application_id"),
                decision=body.get("decision", ""),
                reviewer=admin_principal,
                note=body.get("note", ""),
            )
            return {"ok": True, "application": updated, "metrics": svc.get_metrics()}
        except EarlyAccessError as exc:
            raise _map_error(exc) from None

    @app.route("POST", "/api/features/early_access/invite_batch")
    def invite_batch(request):
        admin_principal = _require_admin(request)
        body = _require_json_object(request, ApiError)
        raw_limit = body.get("limit", 50)
        if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or raw_limit <= 0:
            raise ApiError(400, "INVALID_LIMIT", "limit must be a positive integer")
        svc = _resolve_service()
        try:
            res = svc.invite_batch(limit=raw_limit, actor=admin_principal)
            return {"ok": True, **res}
        except EarlyAccessError as exc:
            raise _map_error(exc) from None

    @app.route("GET", "/api/features/early_access/oauth/start")
    def oauth_start(request):
        _authenticate(request)
        svc = _resolve_service()
        redirect_uri = _first_query(request.query, "redirect_uri")
        try:
            return svc.begin_github_oauth(redirect_uri=redirect_uri)
        except EarlyAccessError as exc:
            raise _map_error(exc) from None

    @app.route("GET", "/api/features/early_access/site")
    def site_index(request):
        _authenticate(request)
        website_dir = _resolve_website_dir(app)
        asset = _first_query(request.query, "asset")
        if asset:
            data, content_type = serve_website_asset(website_dir, asset, inject_base=False)
        else:
            data, content_type = serve_website_asset(website_dir, "index.html", inject_base=True)
        return Response(
            data,
            content_type,
            200,
            {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    @app.route("GET", "/api/features/early_access/site/<asset>")
    def site_asset(request):
        _authenticate(request)
        website_dir = _resolve_website_dir(app)
        asset = str((request.params or {}).get("asset") or "index.html")
        data, content_type = serve_website_asset(website_dir, asset, inject_base=True)
        return Response(
            data,
            content_type,
            200,
            {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )
