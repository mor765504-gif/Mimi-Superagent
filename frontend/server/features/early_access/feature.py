"""UI26 feature boundary for VNext18 Early Access waitlist, admin review, and static website."""
from __future__ import annotations

from collections.abc import Mapping
import hmac
from http.cookies import CookieError, SimpleCookie
import json
import mimetypes
import os
from pathlib import Path
import sys
import tempfile
import threading
from typing import Any
from urllib.parse import unquote

from deploy.mimi_cli.early_access import (
    AppleDeveloperConfig,
    EarlyAccessError,
    EarlyAccessService,
    GitHubOAuthConfig,
    OAUTH_CALLBACK_PATH,
    OAUTH_SESSION_TTL,
    OAUTH_STATE_TTL,
)

_PREFIX = "/api/features/early_access"
_STATE_COOKIE = "mimi_ea_oauth_flow"
_SESSION_COOKIE = "mimi_ea_oauth_session"
_IDENTITY_FIELDS = {"github_id", "github_login", "github_created_at", "email_verified"}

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
    target = root / target_name
    if target.is_symlink() or not target.is_file():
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
    public_routes = {}

    def public_route(method, path):
        def register_public(handler):
            app.route(method, path)(handler)
            public_routes.setdefault(path, {})[method] = handler
            return handler
        return register_public

    def _is_admin(request, principal: str) -> bool:
        configured_token = (
            app.services.get("early_access_admin_token")
            or os.environ.get("MIMI_EARLY_ACCESS_ADMIN_TOKEN")
            or ""
        )
        configured_token = configured_token.strip() if isinstance(configured_token, str) else ""
        headers = request.headers or {}
        provided_token = str(
            headers.get("X-Early-Access-Admin-Token")
            or headers.get("x-early-access-admin-token")
            or ""
        ).strip()

        admins_cfg = app.services.get("early_access_admins")
        if admins_cfg is None:
            admins_cfg = os.environ.get("MIMI_EARLY_ACCESS_ADMINS", "")
        if isinstance(admins_cfg, str):
            admins_cfg = admins_cfg.split(",")
        if not isinstance(admins_cfg, (list, tuple, set, frozenset)):
            admins_cfg = ()
        admins_set = {a.strip() for a in admins_cfg if isinstance(a, str) and a.strip()}

        if configured_token and provided_token and hmac.compare_digest(provided_token.encode(), configured_token.encode()):
            return True
        return principal in admins_set

    def _require_admin(request) -> str:
        auth = request.auth or {}
        principal = auth.get("principal")
        if auth.get("authenticated") is not True or not isinstance(principal, str) or not principal.strip():
            raise ApiError(403, "ADMIN_REQUIRED", "Early-access admin authorization required")
        principal = principal.strip()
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
                oauth_fetcher=app.services.get("early_access_oauth_fetcher"),
            )
            app.services["early_access"] = svc
            return svc

    def _map_error(exc: EarlyAccessError) -> Exception:
        return ApiError(exc.status_code, exc.code, str(exc), exc.details or None)

    def _cookie_value(request, name: str) -> str:
        try:
            cookie = SimpleCookie((request.headers or {}).get("Cookie", ""))
        except CookieError:
            return ""
        return cookie[name].value if name in cookie else ""

    def _session_token(request) -> str:
        authorization = (request.headers or {}).get("Authorization", "")
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer":
            return token.strip()
        return _cookie_value(request, _SESSION_COOKIE)

    def _cookie(name: str, value: str, *, ttl: int, path: str, same_site: str, svc: EarlyAccessService) -> str:
        secure = "; Secure" if svc.site_base_url.startswith("https://") or app.remote_config.tls_cert else ""
        return f"{name}={value}; Max-Age={ttl}; Path={path}; HttpOnly; SameSite={same_site}{secure}"

    def _json_with_cookie(body: dict[str, Any], cookie: str):
        return Response(
            json.dumps(body).encode(), "application/json; charset=utf-8", 200,
            {"Set-Cookie": cookie, "Referrer-Policy": "no-referrer"},
        )

    def _list_requested(request) -> bool:
        raw = _first_query(request.query, "include_applications", "0") or "0"
        return raw.strip().lower() in ("1", "true", "yes")

    @public_route("GET", _PREFIX + "/config")
    def get_config(request):
        svc = _resolve_service()
        cfg = svc.get_public_config()
        cfg["metrics"] = svc.get_metrics()
        return cfg

    @public_route("POST", _PREFIX + "/apply")
    def apply_early_access(request):
        body = _require_json_object(request, ApiError)
        if _IDENTITY_FIELDS.intersection(body):
            raise ApiError(400, "CLIENT_IDENTITY_FORBIDDEN", "GitHub identity and email verification come from the OAuth session")
        svc = _resolve_service()
        source_ip = str(getattr(request, "remote_addr", "127.0.0.1") or "127.0.0.1")
        try:
            res = svc.apply_with_oauth(
                token=_session_token(request),
                testflight_email=body.get("testflight_email"),
                device_model=body.get("device_model") or body.get("device"),
                os_version=body.get("os_version"),
                platform=body.get("platform", "ios"),
                starred_repo=bool(body.get("starred_repo") is True),
                source_ip=source_ip,
            )
            return {"ok": True, **res}
        except EarlyAccessError as exc:
            raise _map_error(exc) from None

    @public_route("GET", _PREFIX + "/status")
    def get_status(request):
        if _list_requested(request):
            _require_admin(request)
            try:
                return _resolve_service().get_status(
                    include_applications=True, status_filter=_first_query(request.query, "status"),
                )
            except EarlyAccessError as exc:
                raise _map_error(exc) from None
        github_id = _first_query(request.query, "github_id")
        application_id = _first_query(request.query, "application_id")
        token = _session_token(request)
        svc = _resolve_service()
        if not token and github_id is None and application_id is None:
            return svc.get_status()
        try:
            return svc.get_applicant_status(token=token, github_id=github_id, application_id=application_id)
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

    @public_route("GET", _PREFIX + "/oauth/start")
    def oauth_start(request):
        svc = _resolve_service()
        redirect_uri = _first_query(request.query, "redirect_uri")
        try:
            payload, nonce = svc.begin_github_oauth(redirect_uri=redirect_uri)
            return _json_with_cookie(payload, _cookie(
                _STATE_COOKIE, nonce, ttl=OAUTH_STATE_TTL, path=OAUTH_CALLBACK_PATH, same_site="Lax", svc=svc,
            ))
        except EarlyAccessError as exc:
            raise _map_error(exc) from None

    @public_route("GET", OAUTH_CALLBACK_PATH)
    @public_route("POST", OAUTH_CALLBACK_PATH)
    def oauth_callback(request):
        if request.method == "POST":
            data = _require_json_object(request, ApiError)
        else:
            data = {key: _first_query(request.query, key) for key in ("state", "code", "error")}
        svc = _resolve_service()
        try:
            token = svc.finish_github_oauth(
                state=data.get("state"), code=data.get("code"),
                browser_nonce=_cookie_value(request, _STATE_COOKIE), denied=bool(data.get("error")),
            )
        except EarlyAccessError as exc:
            raise _map_error(exc) from None
        cookie = _cookie(_SESSION_COOKIE, token, ttl=OAUTH_SESSION_TTL, path=_PREFIX, same_site="Strict", svc=svc)
        if request.method == "POST":
            return _json_with_cookie({"oauth_session_token": token, "expires_in": OAUTH_SESSION_TTL}, cookie)
        return Response(
            b"", "text/plain; charset=utf-8", 303,
            {"Location": _PREFIX + "/site/early-access", "Set-Cookie": cookie, "Referrer-Policy": "no-referrer"},
        )

    @public_route("GET", _PREFIX + "/site")
    def site_index(request):
        website_dir = _resolve_website_dir(app)
        asset = _first_query(request.query, "asset")
        if (asset or "").strip() == "admin":
            _require_admin(request)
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

    @public_route("GET", _PREFIX + "/site/<asset>")
    def site_asset(request):
        website_dir = _resolve_website_dir(app)
        asset = str((request.params or {}).get("asset") or "index.html")
        if asset.strip() == "admin":
            _require_admin(request)
        data, content_type = serve_website_asset(website_dir, asset, inject_base=True)
        return Response(
            data,
            content_type,
            200,
            {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    host_handle = app.handle
    admin_paths = {_PREFIX + "/review", _PREFIX + "/invite_batch"}
    asset_prefix = _PREFIX + "/site/"

    def handle_early_access(request):
        # UI26's feature auth gate precedes route handlers. Dispatch only the public
        # routes here while keeping the HTTP host and origin guards and all host auth intact.
        handlers = public_routes.get(request.path)
        asset = ""
        if request.path.startswith(asset_prefix):
            suffix = request.path[len(asset_prefix):]
            if suffix and "/" not in suffix:
                asset = unquote(suffix)
                handlers = public_routes[asset_prefix + "<asset>"]
        is_admin_view = (
            request.path in admin_paths
            or (request.path == _PREFIX + "/status" and _list_requested(request))
            or (request.path == _PREFIX + "/site" and (_first_query(request.query, "asset") or "").strip() == "admin")
            or asset.strip() == "admin"
        )
        if is_admin_view:
            try:
                return host_handle(request)
            except ApiError as exc:
                if exc.status != 401:
                    raise
                raise ApiError(403, "ADMIN_REQUIRED", "Early-access admin authorization required") from None
        if handlers is None:
            return host_handle(request)
        handler = handlers.get(request.method)
        if handler is None:
            raise ApiError(405, "METHOD_NOT_ALLOWED", "Method is not registered")
        if asset:
            request.params = {"asset": asset}
        return 200, handler(request)

    app.handle = handle_early_access
