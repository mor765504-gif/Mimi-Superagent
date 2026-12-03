"""Mount-v1 adapter. Domain state is exclusively the injected Core service."""
from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

try:
    from server.shared.transport import ApiError
except ImportError:
    from frontend.server.shared.transport import ApiError

PRIVACY_SCOPE_NOTICE = {
    'zh': '仅保护秘秘自身总控及内部辅助模型出网请求，不接管外部 Agent 或第三方站点，普通 API 脱敏不等同硬件级零访问',
    'en': "Protects only Mimi's own coordinator & internal auxiliary model outbound requests; does not intercept external Agents or third-party sites, and standard API redaction is not hardware-level zero-access.",
}

_COVERED_PATHS = (
    'primary_llm_requests',
    'auxiliary_llm_requests',
    'retries',
    'provider_switches',
    'memory_context_injection',
    'search_context_injection',
    'mcp_tool_inputs_and_results',
    'sse_streaming_restore',
)

_EXCLUDED_PATHS = (
    'external_oar_internal_reasoning',
    'global_device_proxy',
    'os_level_network_interception',
    'third_party_sites',
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def _probe_privacy_engine_ready() -> tuple[bool, str | None]:
    has_piighost = importlib.util.find_spec('piighost') is not None
    has_presidio = importlib.util.find_spec('presidio_analyzer') is not None
    if has_piighost and has_presidio:
        return True, None
    return False, 'PRIVACY_ENGINE_UNAVAILABLE'


def _profile_key(profile: Any) -> str:
    if isinstance(profile, dict):
        return str(profile.get('profile_id') or profile.get('id') or profile.get('name') or 'default')
    if isinstance(profile, str) and profile.strip():
        return profile.strip()
    return 'default'


class PrivacyGatewaySettingsStore:
    """Host-scoped privacy gateway state, revocation, and failure readback (PG08)."""

    def __init__(
        self,
        *,
        engine_probe=None,
        hook=None,
        default_enabled: bool = False,
        required: bool = False,
        state_path: Path | str | None = None,
    ):
        self._lock = threading.RLock()
        self._records: dict[tuple[str, str], dict[str, Any]] = {}
        self._engine_probe = engine_probe or _probe_privacy_engine_ready
        self._hook = hook
        self._default_enabled = bool(default_enabled or required)
        self._required = bool(required)
        self._state_path = Path(state_path) if state_path is not None else None
        if self._state_path is not None:
            self._load_locked()

    def bind_hook(self, hook: Any) -> None:
        with self._lock:
            self._hook = hook

    def _load_locked(self) -> None:
        if self._state_path is None or not self._state_path.is_file():
            return
        try:
            raw = json.loads(self._state_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        rows = raw.get('records')
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            principal = row.get('principal')
            profile = row.get('profile')
            if isinstance(principal, str) and principal and isinstance(profile, str) and profile:
                self._records[(principal, profile)] = {
                    'principal': principal,
                    'profile': profile,
                    'enabled': bool(row.get('enabled', self._default_enabled)),
                    'generation': int(row.get('generation', 1)),
                    'version': int(row.get('version', 0)),
                    'revoked': bool(row.get('revoked', False)),
                    'revoked_at': row.get('revoked_at'),
                    'last_failure': row.get('last_failure'),
                }

    def _persist_locked(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = {'version': 1, 'records': list(self._records.values())}
        raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
        fd, tmp = tempfile.mkstemp(prefix='.privacy-settings-', dir=self._state_path.parent)
        try:
            with os.fdopen(fd, 'wb') as out:
                os.fchmod(out.fileno(), 0o600)
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self._state_path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _ensure_record_locked(self, principal: str, profile: Any) -> dict[str, Any]:
        key = (principal, _profile_key(profile))
        rec = self._records.get(key)
        if rec is None:
            rec = {
                'principal': principal,
                'profile': key[1],
                'enabled': self._default_enabled,
                'generation': 1,
                'version': 0,
                'revoked': False,
                'revoked_at': None,
                'last_failure': None,
            }
            self._records[key] = rec
        return rec

    def _project(self, rec: dict[str, Any]) -> dict[str, Any]:
        engine_ready, engine_err = self._engine_probe()
        if self._hook is not None and (
            bool(getattr(self._hook, 'is_passthrough', False))
            or type(self._hook).__name__ == 'PassthroughPrivacyHook'
        ):
            engine_ready, engine_err = False, 'PRIVACY_ENGINE_UNAVAILABLE'
        enabled = bool(rec['enabled'])
        revoked = bool(rec['revoked'])
        last_failure = rec['last_failure'] or (engine_err if enabled and not engine_ready else None)
        if not engine_ready and enabled:
            status = 'unavailable'
        elif revoked:
            status = 'revoked'
        elif last_failure:
            status = 'failed'
        elif enabled:
            status = 'active'
        else:
            status = 'disabled'
        return {
            'enabled': enabled and engine_ready and not revoked,
            'requested_enabled': enabled,
            'required': self._required,
            'mode': 'required' if (enabled and engine_ready and not revoked) else 'off',
            'status': status,
            'engine_ready': engine_ready,
            'generation': rec['generation'],
            'version': rec['version'],
            'revoked': revoked,
            'revoked_at': rec['revoked_at'],
            'last_failure': last_failure,
            'scope_notice': dict(PRIVACY_SCOPE_NOTICE),
            'covered_paths': list(_COVERED_PATHS),
            'excluded_paths': list(_EXCLUDED_PATHS),
        }

    def get(self, principal: str, profile: Any) -> dict[str, Any]:
        with self._lock:
            rec = self._ensure_record_locked(principal, profile)
            return self._project(rec)

    def update(self, principal: str, profile: Any, *, enabled: bool, expected_version: int | None = None) -> dict[str, Any]:
        if type(enabled) is not bool:
            raise ApiError(400, 'INVALID_INPUT', 'enabled must be a boolean')
        if expected_version is not None and (type(expected_version) is not int or expected_version < 0):
            raise ApiError(400, 'INVALID_INPUT', 'expected_version must be a nonnegative integer')
        with self._lock:
            rec = self._ensure_record_locked(principal, profile)
            if expected_version is not None and rec['version'] != expected_version:
                raise ApiError(409, 'VERSION_CONFLICT', 'Privacy settings changed; reload before saving', self._project(rec))
            if self._required and not enabled:
                raise ApiError(403, 'PRIVACY_MODE_REQUIRED', 'Privacy protection cannot be disabled in required mode', self._project(rec))
            engine_ready, engine_err = self._engine_probe()
            if self._hook is not None and (
                bool(getattr(self._hook, 'is_passthrough', False))
                or type(self._hook).__name__ == 'PassthroughPrivacyHook'
            ):
                engine_ready, engine_err = False, 'PRIVACY_ENGINE_UNAVAILABLE'
            if enabled and not engine_ready:
                rec['enabled'] = False
                rec['last_failure'] = engine_err or 'PRIVACY_ENGINE_UNAVAILABLE'
                rec['version'] += 1
                self._persist_locked()
                raise ApiError(503, 'PRIVACY_ENGINE_UNAVAILABLE', 'Privacy gateway engine is unavailable', self._project(rec))
            if enabled:
                if rec['revoked'] or not rec['enabled']:
                    rec['generation'] += 1
                rec['enabled'] = True
                rec['revoked'] = False
                rec['last_failure'] = None
            else:
                rec['enabled'] = False
                rec['generation'] += 1
            rec['version'] += 1
            self._persist_locked()
            return self._project(rec)

    def revoke(self, principal: str, profile: Any) -> dict[str, Any]:
        with self._lock:
            rec = self._ensure_record_locked(principal, profile)
            rec['generation'] += 1
            rec['version'] += 1
            rec['enabled'] = False
            rec['revoked'] = True
            rec['revoked_at'] = _utc_now_iso()
            if self._hook is not None and hasattr(self._hook, 'revoke'):
                try:
                    self._hook.revoke(
                        principal=principal,
                        profile=rec['profile'],
                        account=rec['profile'],
                        min_generation=rec['generation'],
                    )
                except Exception as exc:
                    rec['last_failure'] = type(exc).__name__
            self._persist_locked()
            return self._project(rec)


def register(app):
    def require_auth(request):
        auth = request.auth
        if (not isinstance(auth, dict) or auth.get('authenticated') is not True
                or not isinstance(auth.get('principal'), str) or not auth['principal'].strip()):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
        return auth

    def invoke(request, write=False):
        auth = require_auth(request)
        service = app.services.get('preferences')
        if service is None:
            raise ApiError(503, 'FEATURE_UNAVAILABLE', 'Core preferences service is not registered')
        try:
            if not write:
                return service.get(auth['principal'], auth.get('profile'))
            body = request.json
            if not isinstance(body, dict) or set(body) != {'changes', 'expected_version', 'request_key'}:
                raise ApiError(400, 'INVALID_INPUT', 'Expected changes, expected_version, request_key only')
            return service.save(auth['principal'], auth.get('profile'), body['changes'],
                                expected_version=body['expected_version'], request_key=body['request_key'])
        except ValueError as exc:
            if not hasattr(exc, 'code'):
                raise
            raise ApiError(exc.status, exc.code, str(exc), exc.details) from exc

    def privacy_store() -> PrivacyGatewaySettingsStore:
        store = app.services.get('privacy_gateway_settings')
        if isinstance(store, PrivacyGatewaySettingsStore):
            return store
        store = app.services.get('_privacy_gateway_settings')
        if not isinstance(store, PrivacyGatewaySettingsStore):
            state_root = app.services.get('v18_state_root')
            state_path = (Path(state_root) / 'privacy-settings.json') if state_root else None
            store = PrivacyGatewaySettingsStore(
                hook=app.services.get('privacy_gateway'),
                state_path=state_path,
            )
            app.services['_privacy_gateway_settings'] = store
        return store

    @app.route('GET', '/api/features/preferences')
    def read(request):
        return invoke(request)

    @app.route('PATCH', '/api/features/preferences')
    def update(request):
        return invoke(request, True)

    @app.route('GET', '/api/features/preferences/privacy')
    def read_privacy(request):
        auth = require_auth(request)
        return privacy_store().get(auth['principal'], auth.get('profile'))

    @app.route('PATCH', '/api/features/preferences/privacy')
    def update_privacy(request):
        auth = require_auth(request)
        body = request.json
        if not isinstance(body, dict) or not set(body) <= {'enabled', 'expected_version'} or 'enabled' not in body:
            raise ApiError(400, 'INVALID_INPUT', 'Expected enabled boolean and optional expected_version')
        return privacy_store().update(
            auth['principal'],
            auth.get('profile'),
            enabled=body['enabled'],
            expected_version=body.get('expected_version'),
        )

    @app.route('POST', '/api/features/preferences/privacy/revoke')
    def revoke_privacy(request):
        auth = require_auth(request)
        return privacy_store().revoke(auth['principal'], auth.get('profile'))

    _INTERACTION_MODES = frozenset({'concise', 'balanced', 'detailed'})

    def _personalization_path() -> Path | None:
        state_root = app.services.get('v18_state_root')
        return (Path(state_root) / 'personalization-settings.json') if state_root else None

    def _load_personalization_records() -> dict[str, dict[str, Any]]:
        store = app.services.get('_personalization_settings_records')
        if isinstance(store, dict):
            return store
        records: dict[str, dict[str, Any]] = {}
        path = _personalization_path()
        if path is not None and path.is_file():
            try:
                raw = json.loads(path.read_text(encoding='utf-8'))
                if isinstance(raw, dict) and isinstance(raw.get('records'), dict):
                    records = {str(k): dict(v) for k, v in raw['records'].items() if isinstance(v, dict)}
            except (OSError, ValueError):
                records = {}
        app.services['_personalization_settings_records'] = records
        return records

    def _save_personalization_records(records: dict[str, dict[str, Any]]) -> None:
        path = _personalization_path()
        if path is None:
            return
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        payload = (json.dumps({'version': 1, 'records': records}, ensure_ascii=False, sort_keys=True) + '\n').encode('utf-8')
        fd, tmp = tempfile.mkstemp(prefix='.personalization-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as out:
                os.fchmod(out.fileno(), 0o600)
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _pers_key(auth: dict[str, Any]) -> str:
        return f"{auth['principal']}::{_profile_key(auth.get('profile'))}"

    @app.route('GET', '/api/features/preferences/personalization')
    def read_personalization(request):
        auth = require_auth(request)
        rec = _load_personalization_records().get(_pers_key(auth)) or {
            'custom_instructions': '',
            'interaction_mode': 'balanced',
            'version': 0,
            'updated_at': None,
        }
        return dict(rec)

    @app.route('PATCH', '/api/features/preferences/personalization')
    def update_personalization(request):
        auth = require_auth(request)
        body = request.json
        if not isinstance(body, dict) or not set(body) <= {'custom_instructions', 'interaction_mode'}:
            raise ApiError(400, 'INVALID_INPUT', 'Expected custom_instructions and/or interaction_mode')
        records = _load_personalization_records()
        k = _pers_key(auth)
        cur = dict(records.get(k) or {'custom_instructions': '', 'interaction_mode': 'balanced', 'version': 0})
        if 'custom_instructions' in body:
            ci = body['custom_instructions']
            if not isinstance(ci, str) or len(ci) > 4000:
                raise ApiError(400, 'INVALID_INPUT', 'custom_instructions must be a string up to 4000 characters')
            cur['custom_instructions'] = ci
        if 'interaction_mode' in body:
            mode = str(body['interaction_mode'] or '').strip().lower()
            if mode not in _INTERACTION_MODES:
                raise ApiError(400, 'INVALID_INPUT', f'interaction_mode must be one of {sorted(_INTERACTION_MODES)}')
            cur['interaction_mode'] = mode
        cur['version'] = int(cur.get('version', 0)) + 1
        cur['updated_at'] = _utc_now_iso()
        records[k] = cur
        _save_personalization_records(records)
        return dict(cur)
