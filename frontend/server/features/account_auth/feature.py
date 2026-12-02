"""UI26 feature boundary for VNext18 AccountAuthAuthority (`/api/features/auth/*`)."""
from __future__ import annotations

from base64 import b64decode
from collections.abc import Mapping
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.security.vault import normalize_origin
from deploy.mimi_cli.account_auth import (
    AccountAuthAuthority,
    AccountAuthError,
    AccountDeletionBlockedError,
    AccountDeletionConfirmationRequiredError,
    AccountLinkError,
    DevicePairingError,
    DisallowedScopeError,
    OAuthCallbackError,
    OAuthStateError,
    ProviderConfigError,
    ProviderSurfaceError,
    RedirectUriError,
    SessionAuthError,
    TokenVerificationError,
)


def _import_server_primitives():
    try:
        from server.app import Response
        from server.auth.host import HostSessions
        from server.shared.transport import ApiError
        return Response, HostSessions, ApiError
    except ImportError:
        from frontend.server.app import Response
        from frontend.server.auth.host import HostSessions
        from frontend.server.shared.transport import ApiError
        return Response, HostSessions, ApiError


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


def _extract_session_token(request) -> str | None:
    headers = request.headers or {}
    auth_hdr = headers.get("Authorization") or headers.get("authorization") or ""
    if isinstance(auth_hdr, str) and auth_hdr.startswith("Bearer "):
        tok = auth_hdr[7:].strip()
        if tok and not tok.startswith("mimi_rt_"):
            return tok
    cookie_hdr = headers.get("Cookie") or headers.get("cookie") or ""
    if isinstance(cookie_hdr, str) and cookie_hdr:
        jar = SimpleCookie()
        try:
            jar.load(cookie_hdr)
        except Exception:
            return None
        item = jar.get("mimi_session")
        if item is not None and item.value:
            return item.value
    return None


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
    if not app.fixture:
        root = Path(tempfile.mkdtemp(prefix="mimi-v18-auth-")).resolve()
        os.chmod(root, 0o700)
        app.services["v18_state_root"] = root
        return root
    return None


def register(app):
    """Register `/api/features/auth/*` routes on a UI26 `App` instance."""
    Response, HostSessions, ApiError = _import_server_primitives()
    init_lock = threading.RLock()

    def _resolve_authority() -> AccountAuthAuthority:
        with init_lock:
            auth = app.services.get("account_auth")
            if auth is not None:
                return auth
            state_root = _infer_state_root(app)
            if state_root is None:
                raise ApiError(503, "FEATURE_UNAVAILABLE", "account_auth service is not configured")
            registry = app.services.get("auth_registry")
            auth = AccountAuthAuthority(
                db_path=state_root / "account_auth.sqlite3",
                registry=registry,
            )
            app.services["account_auth"] = auth
            return auth

    # Wire host session authentication immediately if possible so protected routes authenticate cleanly.
    if app.auth_provider is None:
        try:
            authority = _resolve_authority()
            verify_session, identity_for = authority.host_session_adapter(
                cookie_name="mimi_session",
                default_profile="default",
            )
            app.set_auth_provider(HostSessions(verify_session, identity_for))
        except ApiError:
            pass

    def _map_auth_error(exc: AccountAuthError) -> ApiError:
        if isinstance(exc, (SessionAuthError, TokenVerificationError)):
            return ApiError(401, exc.code, str(exc), exc.details or None)
        if isinstance(exc, AccountDeletionBlockedError):
            return ApiError(409, exc.code, str(exc), exc.details or None)
        if isinstance(exc, AccountDeletionConfirmationRequiredError):
            return ApiError(400, exc.code, str(exc), exc.details or None)
        if isinstance(exc, AccountLinkError):
            if exc.code == "E_LINK_AUTH_REQUIRED":
                return ApiError(401, exc.code, str(exc), exc.details or None)
            if exc.code in ("E_IDENTITY_ALREADY_BOUND", "E_CANNOT_UNLINK_LAST_IDENTITY"):
                return ApiError(409, exc.code, str(exc), exc.details or None)
            if exc.code == "E_IDENTITY_NOT_FOUND":
                return ApiError(404, exc.code, str(exc), exc.details or None)
            return ApiError(400, exc.code, str(exc), exc.details or None)
        if isinstance(exc, DevicePairingError):
            if exc.code == "E_CROSS_ACCOUNT_DENIED":
                return ApiError(403, exc.code, str(exc), exc.details or None)
            if exc.code == "E_DEVICE_NOT_FOUND":
                return ApiError(404, exc.code, str(exc), exc.details or None)
            return ApiError(400, exc.code, str(exc), exc.details or None)
        if isinstance(
            exc,
            (
                ProviderConfigError,
                ProviderSurfaceError,
                RedirectUriError,
                DisallowedScopeError,
                OAuthStateError,
                OAuthCallbackError,
            ),
        ):
            return ApiError(400, exc.code, str(exc), exc.details or None)
        return ApiError(400, exc.code, str(exc), exc.details or None)

    def _require_token(request) -> str:
        tok = _extract_session_token(request)
        if not tok:
            raise ApiError(401, "AUTH_REQUIRED", "Valid session token is required")
        return tok

    def _secure_cookie_attr() -> str:
        remote_cfg = getattr(app, "remote_config", None)
        if remote_cfg is not None and getattr(remote_cfg, "enabled", False) and getattr(remote_cfg, "tls_cert", None):
            return "; Secure"
        return ""

    def _login_response(result, **extra):
        payload = {
            **result.to_public_dict(),
            "session_token": result.raw_session_token,
            **extra,
        }
        cookie_val = (
            f"mimi_session={result.raw_session_token}; Path=/; HttpOnly; SameSite=Strict"
            f"{_secure_cookie_attr()}"
        )
        return 200, Response(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
            200,
            {"Set-Cookie": cookie_val, "Cache-Control": "no-store"},
        )

    def _passkey_text(body, key, *, default=None) -> str:
        value = body.get(key, default)
        if not isinstance(value, str) or not value.strip() or len(value) > 256 or not value.isprintable():
            raise ApiError(400, "INVALID_INPUT", f"{key} must be a non-empty string")
        return value.strip()

    def _passkey_context(request, body, authority):
        # The authority owns the RP, the configured origin allowlist and the durable device state.
        rp = authority._passkey_rp
        if rp is None:
            raise ApiError(503, "E_PASSKEY_UNAVAILABLE", "Mimi Passkey service is unavailable")
        headers = request.headers or {}
        header_origin = headers.get("Origin", headers.get("origin"))
        origin = header_origin if header_origin is not None else body.get("origin", rp.allowed_origins[0])
        try:
            origin = rp.assert_mimi_rp_origin(origin)
            for key in ("origin", "target_origin"):
                if key in body and rp.assert_mimi_rp_origin(body[key]) != origin:
                    raise PluginContractError("E_GRANT_DENIED", "Passkey origin mismatch")
            for key in ("rp_id", "target_rp_id"):
                if key in body:
                    rp.assert_mimi_rp_origin(origin, rp_id=_passkey_text(body, key))
        except ValueError:
            raise ApiError(403, "E_PASSKEY_ORIGIN_DENIED", "Passkey requires the configured Mimi RP and origin",
                           {"requires_user_takeover": True}) from None
        return rp, origin

    def _passkey_proof(body, origin):
        challenge_id = body.get("challenge_id")
        response = body.get("response")
        if not challenge_id or not isinstance(response, Mapping):
            raise ApiError(400, "E_PASSKEY_PROOF_REQUIRED", "A WebAuthn challenge ID and response are required")
        challenge_id = _passkey_text(body, "challenge_id")
        try:
            encoded = response["response"]["clientDataJSON"]
            client_data = json.loads(b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True))
            if not isinstance(client_data, Mapping):
                raise ValueError("clientDataJSON must be an object")
            matches = normalize_origin(client_data.get("origin")) == origin and client_data.get("crossOrigin", False) is False
        except (KeyError, TypeError, ValueError):
            raise ApiError(400, "E_PASSKEY_INVALID_RESPONSE", "Invalid WebAuthn client data") from None
        if not matches:
            raise ApiError(403, "E_PASSKEY_ORIGIN_DENIED", "WebAuthn client origin does not match the Mimi request")
        return challenge_id, response

    def _passkey_account(body, authority, token):
        if token is None:
            return _passkey_text(body, "account_id")
        _, account = authority.verify_session_token(token)
        if "account_id" in body and body["account_id"] != account.account_id:
            raise ApiError(403, "E_CROSS_ACCOUNT_DENIED", "Passkey login account does not match the Mimi session")
        return account.account_id

    def _map_passkey_error(exc: PluginContractError) -> ApiError:
        if exc.code in ("E_AUTH_REQUIRED", "E_AUTH_EXPIRED"):
            return ApiError(401, exc.code, "Passkey challenge or credential is unavailable")
        if exc.code == "E_BAD_MANIFEST":
            return ApiError(400, exc.code, "Invalid passkey request")
        return ApiError(403, exc.code, "Passkey ceremony rejected")

    @app.route("GET", "/api/features/auth/providers")
    def providers(request):
        authority = _resolve_authority()
        region = (_first_query(request.query, "region", "domestic") or "domestic").strip().lower()
        client_surface = (_first_query(request.query, "client_surface", "desktop_web") or "desktop_web").strip()
        try:
            entry = authority.registry.get_login_entry_options(
                region=region,
                client_surface=client_surface,
            )
            readiness = authority.registry.evaluate_readiness_summary()
            all_providers = [cfg.to_public_dict() for cfg in authority.registry.list_providers()]
            return {
                **entry,
                "all_providers": all_providers,
                "readiness": readiness,
            }
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

    @app.route("POST", "/api/features/auth/start")
    def start(request):
        authority = _resolve_authority()
        body = _require_json_object(request, ApiError)
        provider_id = body.get("provider_id")
        redirect_uri = body.get("redirect_uri")
        if not isinstance(provider_id, str) or not provider_id.strip():
            raise ApiError(400, "INVALID_INPUT", "provider_id is required")
        if not isinstance(redirect_uri, str) or not redirect_uri.strip():
            raise ApiError(400, "INVALID_INPUT", "redirect_uri is required")

        client_surface = str(body.get("client_surface") or "desktop_web").strip()
        scopes = body.get("scopes")
        if scopes is not None and (not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes)):
            raise ApiError(400, "INVALID_INPUT", "scopes must be a list of strings")
        flow_type = str(body.get("flow_type") or "login").strip().lower()

        try:
            if flow_type == "link":
                token = _require_token(request)
                auth_req = authority.begin_oauth_link(
                    token,
                    provider_id.strip(),
                    redirect_uri=redirect_uri.strip(),
                    client_surface=client_surface,
                    scopes=scopes,
                )
            elif flow_type == "login":
                auth_req = authority.begin_oauth_login(
                    provider_id.strip(),
                    redirect_uri=redirect_uri.strip(),
                    client_surface=client_surface,
                    scopes=scopes,
                )
            else:
                raise ApiError(400, "INVALID_INPUT", "flow_type must be 'login' or 'link'")
            return auth_req.to_dict()
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

    @app.route("POST", "/api/features/auth/callback")
    def callback(request):
        authority = _resolve_authority()
        body = _require_json_object(request, ApiError)
        state = body.get("state")
        redirect_uri = body.get("redirect_uri")
        if not isinstance(state, str) or not state.strip():
            raise ApiError(400, "E_INVALID_OR_REPLAYED_STATE", "state is required")
        if not isinstance(redirect_uri, str) or not redirect_uri.strip():
            raise ApiError(400, "E_INVALID_REDIRECT_URI", "redirect_uri is required")

        active_token = _extract_session_token(request)
        try:
            result = authority.complete_oauth_callback(
                state=state.strip(),
                redirect_uri=redirect_uri.strip(),
                code=body.get("code"),
                error=body.get("error"),
                error_description=body.get("error_description"),
                provider_id=body.get("provider_id"),
                active_session_token=active_token,
                device_label=body.get("device_label"),
                platform=str(body.get("platform") or "desktop_web"),
                primary_region=str(body.get("primary_region") or "domestic"),
            )
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

        return _login_response(result)

    @app.route("POST", "/api/features/auth/passkey/register/begin")
    def passkey_register_begin(request):
        authority = _resolve_authority()
        body = _require_json_object(request, ApiError)
        _, origin = _passkey_context(request, body, authority)
        label = _passkey_text(body, "device_label", default="Local Passkey")
        token = _extract_session_token(request)
        try:
            if token is not None:
                return authority.enroll_local_passkey(token, device_label=label, origin=origin)
            return authority.begin_local_passkey_signup(
                display_name=_passkey_text(body, "display_name"), device_label=label, origin=origin,
                primary_region=_passkey_text(body, "primary_region", default="domestic"),
            )
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None
        except PluginContractError as exc:
            raise _map_passkey_error(exc) from None

    @app.route("POST", "/api/features/auth/passkey/register/complete")
    def passkey_register_complete(request):
        authority = _resolve_authority()
        body = _require_json_object(request, ApiError)
        _, origin = _passkey_context(request, body, authority)
        challenge_id, response = _passkey_proof(body, origin)
        platform = _passkey_text(body, "platform", default="macos_native")
        token = _extract_session_token(request)
        try:
            with authority._lock:
                if token is not None:
                    device = authority.complete_local_passkey_enrollment(
                        token, challenge_id, response, origin=origin, platform=platform,
                    )
                    return {"ok": True, "device": device.to_dict(), "passkey": {"enrolled": True}}
                result = authority.complete_local_passkey_signup(
                    challenge_id, response, origin=origin, platform=platform,
                )
            return _login_response(result, ok=True, authenticated=True, passkey={"enrolled": True})
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None
        except PluginContractError as exc:
            raise _map_passkey_error(exc) from None

    @app.route("POST", "/api/features/auth/passkey/verify/begin")
    def passkey_verify_begin(request):
        authority = _resolve_authority()
        body = _require_json_object(request, ApiError)
        _, origin = _passkey_context(request, body, authority)
        try:
            account_id = _passkey_account(body, authority, _extract_session_token(request))
            return authority.begin_local_passkey_login(account_id=account_id, origin=origin)
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None
        except PluginContractError as exc:
            raise _map_passkey_error(exc) from None

    @app.route("POST", "/api/features/auth/passkey/verify")
    def passkey_verify(request):
        authority = _resolve_authority()
        body = _require_json_object(request, ApiError)
        _, origin = _passkey_context(request, body, authority)
        challenge_id, response = _passkey_proof(body, origin)
        try:
            # Keep RP verification and session issuance ordered with device revocation.
            with authority._lock:
                account_id = _passkey_account(body, authority, _extract_session_token(request))
                result = authority.complete_local_passkey_login(
                    account_id=account_id, challenge_id=challenge_id, response=response, origin=origin,
                )
            return _login_response(result, ok=True, authenticated=True, passkey={"enrolled": True})
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None
        except PluginContractError as exc:
            raise _map_passkey_error(exc) from None

    @app.route("GET", "/api/features/auth/passkey/devices")
    def passkey_devices(request):
        authority = _resolve_authority()
        token = _require_token(request)
        rp, _ = _passkey_context(request, {}, authority)
        try:
            _, account = authority.verify_session_token(token)
            devices = rp.list_devices(principal=account.account_id, profile="local", account=account.account_id)
            return {"devices": [device.to_dict() for device in devices]}
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

    @app.route("POST", "/api/features/auth/passkey/revoke")
    def passkey_revoke(request):
        authority = _resolve_authority()
        token = _require_token(request)
        body = _require_json_object(request, ApiError)
        rp, _ = _passkey_context(request, body, authority)
        device_id = _passkey_text(body, "device_id")
        try:
            with authority._lock:
                _, account = authority.verify_session_token(token)
                devices = rp.list_devices(principal=account.account_id, profile="local", account=account.account_id)
                if not any(device.device_id == device_id for device in devices):
                    raise ApiError(404, "E_DEVICE_NOT_FOUND", "Unknown Mimi passkey device")
                device = authority.unbind_device(token, device_id=device_id, reason="passkey_revoked")
            return {"ok": True, "device": device.to_dict()}
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

    @app.route("GET", "/api/features/auth/session")
    def session_info(request):
        authority = _resolve_authority()
        token = _require_token(request)
        try:
            sess, account = authority.verify_session_token(token)
            identities = [i.to_dict() for i in authority.list_identities(token)]
            devices = [d.to_dict() for d in authority.list_devices(token)]
            return {
                "authenticated": True,
                "account": account.to_dict(),
                "session": sess.to_dict(),
                "identities": identities,
                "devices": devices,
            }
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

    @app.route("POST", "/api/features/auth/logout")
    def logout(request):
        authority = _resolve_authority()
        token = _require_token(request)
        body = _require_json_object(request, ApiError)
        reason = str(body.get("reason") or "user_logout")
        revoke_all = bool(body.get("revoke_all", False))
        try:
            if revoke_all:
                _sess, account = authority.verify_session_token(token)
                revoked_count = authority.revoke_all_sessions(account.account_id, reason=reason)
                payload = {"ok": True, "revoked_all": True, "revoked_count": revoked_count}
            else:
                sess = authority.logout(token, reason=reason)
                payload = {"ok": True, "revoked_all": False, "session": sess.to_dict()}
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

        clear_cookie = f"mimi_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{_secure_cookie_attr()}"
        return 200, Response(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
            200,
            {"Set-Cookie": clear_cookie},
        )

    @app.route("POST", "/api/features/auth/devices/revoke")
    def revoke_device(request):
        authority = _resolve_authority()
        token = _require_token(request)
        body = _require_json_object(request, ApiError)
        device_id = body.get("device_id")
        if not isinstance(device_id, str) or not device_id.strip():
            raise ApiError(400, "INVALID_INPUT", "device_id is required")
        reason = str(body.get("reason") or "device_unbound")
        try:
            dev = authority.unbind_device(token, device_id=device_id.strip(), reason=reason)
            return {"ok": True, "device": dev.to_dict()}
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

    @app.route("POST", "/api/features/auth/unlink")
    def unlink(request):
        authority = _resolve_authority()
        token = _require_token(request)
        body = _require_json_object(request, ApiError)
        identity_id = body.get("identity_id")
        if not isinstance(identity_id, str) or not identity_id.strip():
            raise ApiError(400, "INVALID_INPUT", "identity_id is required")
        try:
            ident = authority.unlink_identity(token, identity_id=identity_id.strip())
            return {"ok": True, "identity": ident.to_dict()}
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

    @app.route("POST", "/api/features/auth/delete")
    def delete_account(request):
        authority = _resolve_authority()
        token = _require_token(request)
        body = _require_json_object(request, ApiError)
        ack = bool(body.get("acknowledge_billing_audit_retention", False))
        reason = str(body.get("reason") or "user_requested")
        try:
            res = authority.delete_account(
                token,
                acknowledge_billing_audit_retention=ack,
                reason=reason,
            )
        except AccountAuthError as exc:
            raise _map_auth_error(exc) from None

        clear_cookie = f"mimi_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{_secure_cookie_attr()}"
        return 200, Response(
            json.dumps(res, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
            200,
            {"Set-Cookie": clear_cookie},
        )

    @app.route("GET", "/api/features/auth/identity-scope")
    def identity_scope(request):
        authority = _resolve_authority()
        token = _extract_session_token(request)
        signed_in = False
        account_dict = None
        if token:
            try:
                _sess, account = authority.verify_session_token(token)
                signed_in = True
                account_dict = account.to_dict()
            except AccountAuthError:
                signed_in = False
        return {
            "decoupled": True,
            "mimi_account_required_for_byok": False,
            "mimi_account_required_for_cloud_pc": False,
            "mimi_account": {
                "signed_in": signed_in,
                "account": account_dict,
            },
        }
