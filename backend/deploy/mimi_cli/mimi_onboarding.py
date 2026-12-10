"""Private, one-time provider configuration for a Mimi-owned state directory.

The HTTP host is responsible for authentication and same-origin checks before
calling this module. The provider credential is never returned to that host.
"""
from datetime import datetime, timezone
import base64
import hashlib
import fcntl
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
import threading
import time


OFFICIAL_PROVIDER = 'deepseek'
OFFICIAL_MODEL = 'deepseek-flash'
OFFICIAL_ENDPOINT = 'https://api.deepseek.com/v1'
PROVIDER_KEYS = {'openrouter': 'OPENROUTER_API_KEY', 'openai': 'OPENAI_API_KEY',
                 'anthropic': 'ANTHROPIC_API_KEY', 'deepseek': 'DEEPSEEK_API_KEY',
                 'google': 'GEMINI_API_KEY'}
OAUTH_PROVIDERS = frozenset({'openai-codex'})
SUPPORTED_PROVIDERS = frozenset(PROVIDER_KEYS) | OAUTH_PROVIDERS
LOCAL_CONTINUOUS_LEARNING_DEFER_MODES = frozenset({'auto', 'never'})
DEFAULT_SKILL_CREATION_NUDGE_INTERVAL = 10
VALID_HARNESS_BACKENDS = frozenset({'hermes', 'unified'})
DEFAULT_HARNESS_BACKEND = 'hermes'


def resolve_harness_backend(config=None, env=None):
    """Resolve active runtime harness backend ('hermes' default until live verification completes)."""
    env_map = os.environ if env is None else env
    raw_env = str(env_map.get('MIMI_HARNESS_BACKEND') or '').strip().lower()
    if raw_env:
        if raw_env not in VALID_HARNESS_BACKENDS:
            raise ValueError('unsupported_harness_backend:' + raw_env)
        return raw_env
    if isinstance(config, dict):
        raw_cfg = str(config.get('harness_backend') or '').strip().lower()
        if raw_cfg:
            if raw_cfg not in VALID_HARNESS_BACKENDS:
                raise ValueError('unsupported_harness_backend:' + raw_cfg)
            return raw_cfg
    return DEFAULT_HARNESS_BACKEND


def normalize_model_roles_projection(raw_roles, *, fallback_provider=None, fallback_model=None):
    """Normalize coordinator/auxiliary/worker model_roles mapping for unified harness & Hermes projection."""
    roles = {}
    source = raw_roles if isinstance(raw_roles, dict) else {}
    for role_id in ('coordinator', 'auxiliary', 'worker'):
        entry = source.get(role_id)
        if isinstance(entry, dict) and entry.get('provider_id') and entry.get('model_id'):
            roles[role_id] = {
                'provider_id': str(entry['provider_id']).strip(),
                'model_id': str(entry['model_id']).strip(),
                **(
                    {'reasoning_effort': str(entry['reasoning_effort']).strip().lower()}
                    if entry.get('reasoning_effort')
                    else {}
                ),
            }
        elif role_id == 'coordinator' and fallback_provider and fallback_model:
            roles[role_id] = {
                'provider_id': str(fallback_provider).strip(),
                'model_id': str(fallback_model).strip(),
            }
    return roles


def normalize_local_continuous_learning_config(raw=None):
    """Normalize and validate explicit MGRS 0.2 local continuous learning grant/config.

    Disabled by default (explicit opt-in grant). Learning NEVER grants new action
    permissions and targets local profile Native Skills only (P6 managed skills
    remain strictly immutable).
    """
    if raw is None:
        return {
            'enabled': False,
            'defer': 'auto',
            'curator_enabled': False,
            'creation_nudge_interval': 0,
            'grant_scope': 'local_native_skills_only',
            'grants_new_permissions': False,
            'granted_by': None,
            'granted_at': None,
        }
    if isinstance(raw, bool):
        enabled = raw
        return {
            'enabled': enabled,
            'defer': 'auto',
            'curator_enabled': enabled,
            'creation_nudge_interval': DEFAULT_SKILL_CREATION_NUDGE_INTERVAL if enabled else 0,
            'grant_scope': 'local_native_skills_only',
            'grants_new_permissions': False,
            'granted_by': 'owner' if enabled else None,
            'granted_at': None,
        }
    if not isinstance(raw, dict):
        raise ValueError('local_continuous_learning_config_invalid')
    allowed_keys = {
        'enabled',
        'defer',
        'background_review_defer',
        'curator_enabled',
        'creation_nudge_interval',
        'grant_scope',
        'grants_new_permissions',
        'granted_by',
        'granted_at',
    }
    if set(raw) - allowed_keys:
        raise ValueError('local_continuous_learning_unknown_fields')
    if raw.get('grants_new_permissions') is True:
        raise ValueError('continuous_learning_cannot_grant_permissions')
    grant_scope = raw.get('grant_scope', 'local_native_skills_only')
    if grant_scope != 'local_native_skills_only':
        raise ValueError('local_continuous_learning_invalid_scope')
    enabled_raw = raw.get('enabled', False)
    if not isinstance(enabled_raw, bool):
        raise ValueError('local_continuous_learning_enabled_bool_required')
    enabled = enabled_raw
    defer_raw = raw.get('defer', raw.get('background_review_defer', 'auto'))
    if not isinstance(defer_raw, str) or defer_raw.strip().lower() not in LOCAL_CONTINUOUS_LEARNING_DEFER_MODES:
        raise ValueError('local_continuous_learning_invalid_defer')
    defer = defer_raw.strip().lower()
    curator_raw = raw.get('curator_enabled', enabled)
    if not isinstance(curator_raw, bool):
        raise ValueError('local_continuous_learning_curator_bool_required')
    curator_enabled = bool(enabled and curator_raw)
    if 'creation_nudge_interval' in raw and raw['creation_nudge_interval'] is not None:
        nudge_raw = raw['creation_nudge_interval']
        if isinstance(nudge_raw, bool) or not isinstance(nudge_raw, int) or nudge_raw < 0:
            raise ValueError('local_continuous_learning_invalid_nudge_interval')
        nudge_interval = nudge_raw if enabled else 0
    else:
        nudge_interval = DEFAULT_SKILL_CREATION_NUDGE_INTERVAL if enabled else 0
    granted_by = raw.get('granted_by')
    if granted_by is not None and (not isinstance(granted_by, str) or not granted_by.strip()):
        raise ValueError('local_continuous_learning_invalid_granted_by')
    granted_at = raw.get('granted_at')
    if granted_at is not None and not isinstance(granted_at, str):
        raise ValueError('local_continuous_learning_invalid_granted_at')
    return {
        'enabled': enabled,
        'defer': defer,
        'curator_enabled': curator_enabled,
        'creation_nudge_interval': nudge_interval,
        'grant_scope': 'local_native_skills_only',
        'grants_new_permissions': False,
        'granted_by': granted_by.strip() if isinstance(granted_by, str) else ('owner' if enabled else None),
        'granted_at': granted_at,
    }


def route_policy(provider, model):
    if provider in OAUTH_PROVIDERS:
        return {'kind': 'oauth', 'profiles': ['default']}
    official = provider == OFFICIAL_PROVIDER and model == OFFICIAL_MODEL
    return {'kind': 'official' if official else 'byok',
            'profiles': ['default', 'ai-daily'] if official else ['default']}


def _decode_jwt_claims_nonsecret(token):
    """Extract only non-secret JWT claims (exp, email, plan, account_id) in memory."""
    if not isinstance(token, str) or token.count('.') < 2:
        return {}
    try:
        payload_b64 = token.split('.')[1]
        padded = payload_b64 + '=' * (-len(payload_b64) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
        return decoded if isinstance(decoded, dict) else {}
    except Exception:
        return {}


def _mask_email_nonsecret(value):
    if not isinstance(value, str) or '@' not in value:
        return None
    local, domain = value.split('@', 1)
    prefix = local[:1] if len(local) <= 2 else local[:2]
    return f'{prefix}***@{domain}'


def _mask_id_nonsecret(value):
    if not isinstance(value, str) or not value.strip():
        return None
    clean = value.strip()
    if len(clean) <= 6:
        return clean[:2] + '****'
    return clean[:4] + '****' + clean[-4:]


def _find_codex_cli_binary():
    home = Path.home()
    candidates = [
        shutil.which('codex'),
        '/opt/homebrew/bin/codex',
        '/usr/local/bin/codex',
        str(home / '.local/bin/codex'),
        str(home / '.npm-global/bin/codex'),
    ]
    for item in candidates:
        if not item:
            continue
        p = Path(item)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def _inspect_oauth_token_bundle(tokens, *, raw_auth=None, source_label='codex_auth_json'):
    if not isinstance(tokens, dict):
        return None
    access_tok = tokens.get('access_token')
    refresh_tok = tokens.get('refresh_token')
    id_tok = tokens.get('id_token')
    has_access = isinstance(access_tok, str) and bool(access_tok.strip())
    has_refresh = isinstance(refresh_tok, str) and bool(refresh_tok.strip())
    if not (has_access or has_refresh):
        return None

    claims = _decode_jwt_claims_nonsecret(access_tok or '')
    id_claims = _decode_jwt_claims_nonsecret(id_tok or '')
    auth_claims = claims.get('https://api.openai.com/auth')
    if not isinstance(auth_claims, dict):
        auth_claims = id_claims.get('https://api.openai.com/auth')
    if not isinstance(auth_claims, dict):
        auth_claims = {}

    exp = claims.get('exp') or id_claims.get('exp')
    now = time.time()
    # Treat as expired when exp is in the past and no refresh token exists to renew it.
    expired = bool(isinstance(exp, (int, float)) and exp <= now and not has_refresh)
    expires_at = (
        datetime.fromtimestamp(float(exp), tz=timezone.utc).isoformat().replace('+00:00', 'Z')
        if isinstance(exp, (int, float))
        else None
    )
    email = (
        id_claims.get('email')
        or claims.get('email')
        or (raw_auth.get('email') if isinstance(raw_auth, dict) and isinstance(raw_auth.get('email'), str) else None)
    )
    account_id = tokens.get('account_id') or auth_claims.get('chatgpt_account_id')
    plan_type = auth_claims.get('chatgpt_plan_type') or (
        raw_auth.get('auth_mode') if isinstance(raw_auth, dict) and isinstance(raw_auth.get('auth_mode'), str) else None
    )
    return {
        'state': 'expired' if expired else 'ready',
        'detected': True,
        'ready': not expired,
        'expired': expired,
        'has_refresh_token': has_refresh,
        'auth_source': source_label,
        'plan_type': str(plan_type) if plan_type else None,
        'email_masked': _mask_email_nonsecret(email),
        'account_id_masked': _mask_id_nonsecret(str(account_id) if account_id else None),
        'expires_at': expires_at,
    }


def inspect_codex_oauth_session(*, state_root=None, codex_auth_path=None):
    """Inspect official Codex / Hermes OAuth login readiness without exposing raw tokens.

    Read-only: never modifies existing login files and never returns, logs, or copies tokens.
    """
    cli_path = _find_codex_cli_binary()
    base = {
        'state': 'missing',
        'detected': False,
        'ready': False,
        'expired': False,
        'has_refresh_token': False,
        'auth_source': 'none',
        'plan_type': None,
        'email_masked': None,
        'account_id_masked': None,
        'expires_at': None,
        'cli_available': bool(cli_path),
        'cli_path': cli_path,
        'detail': 'No active Codex OAuth session found. Sign in with official Codex login, then refresh. / 未检测到有效的 Codex 官方登录会话，请先完成官方登录再刷新。',
    }

    candidates = []
    if state_root is not None:
        candidates.append(('hermes_auth_json', Path(state_root).expanduser() / 'hermes-home' / 'auth.json'))
    if codex_auth_path is not None:
        candidates.append(('codex_auth_json', Path(codex_auth_path).expanduser()))
    else:
        codex_home = os.environ.get('CODEX_HOME')
        if codex_home:
            candidates.append(('codex_auth_json', Path(codex_home).expanduser() / 'auth.json'))
        else:
            candidates.append(('codex_auth_json', Path.home() / '.codex' / 'auth.json'))

    saw_expired = None
    saw_invalid = False
    for source_label, path in candidates:
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            saw_invalid = True
            continue
        if not isinstance(raw, dict):
            saw_invalid = True
            continue

        if source_label == 'hermes_auth_json':
            providers = raw.get('providers')
            entry = providers.get('openai-codex') if isinstance(providers, dict) else None
            tokens = entry.get('tokens') if isinstance(entry, dict) and isinstance(entry.get('tokens'), dict) else entry
            parsed = _inspect_oauth_token_bundle(tokens, raw_auth=entry if isinstance(entry, dict) else raw, source_label=source_label)
        else:
            tokens = raw.get('tokens') if isinstance(raw.get('tokens'), dict) else raw
            parsed = _inspect_oauth_token_bundle(tokens, raw_auth=raw, source_label=source_label)

        if parsed is None:
            continue
        if parsed['ready']:
            result = dict(base, **parsed)
            result['detail'] = 'Active official Codex OAuth session detected. / 已检测到有效的 Codex 官方登录会话。'
            return result
        if parsed['expired'] and saw_expired is None:
            saw_expired = dict(base, **parsed)
            saw_expired['detail'] = 'Codex OAuth session has expired and cannot be refreshed automatically. Sign in again via official Codex login. / Codex 官方登录会话已过期且无法自动刷新，请重新进行官方登录。'

    if saw_expired is not None:
        return saw_expired
    if saw_invalid:
        return dict(
            base,
            state='invalid',
            auth_source='codex_auth_invalid',
            detail='Local Codex auth file is unreadable or malformed. Re-authenticate via official Codex login. / 本地 Codex 认证文件无法解析，请重新完成官方登录。',
        )
    return base


def _official_name(value):
    # Match bare DeepSeek in pinned custom_provider_aliases. Native replaces
    # literal spaces and expands one custom: prefix, without recursive stripping.
    identity = str(value or '').strip().lower().replace(' ', '-')
    if identity.startswith('custom:'):
        identity = identity.split(':', 1)[1]
    return identity == OFFICIAL_PROVIDER


class Onboarding:
    def __init__(self, state_root, config_path):
        self.root = Path(state_root).resolve(strict=True)
        self.path = Path(config_path).absolute()
        st = self.root.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError('state_root_must_be_private_and_owned')
        if not (self.root / 'mimi-setup.json').is_file():
            raise ValueError('mimi_setup_required')

    def _read(self):
        try:
            st = self.path.lstat()
        except FileNotFoundError:
            return {'version': 1}
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError('private_config_required')
        data = json.loads(self.path.read_text())
        if not isinstance(data, dict) or data.get('version') != 1:
            raise ValueError('unsupported_config_version')
        return data

    def _configured(self, data):
        if not all(isinstance(data.get(k), str) and data[k].strip() for k in
                   ('model', 'provider', 'workspace')):
            return False
        workspace = Path(data['workspace']).expanduser()
        if not workspace.is_dir():
            return False
        provider = data['provider'].strip()
        if provider in OAUTH_PROVIDERS:
            return data.get('auth_mode') == 'oauth' and not str(data.get('provider_key_file') or '').strip()
        if not (isinstance(data.get('provider_key_file'), str) and data['provider_key_file'].strip()):
            return False
        key = Path(data['provider_key_file']).expanduser()
        try:
            st = key.lstat()
            return (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                    and not st.st_mode & 0o077 and bool(key.read_text().strip()))
        except OSError:
            return False

    def codex_oauth_status(self, *, codex_auth_path=None):
        return inspect_codex_oauth_session(state_root=self.root, codex_auth_path=codex_auth_path)

    def _require_codex_oauth_ready(self, *, codex_auth_path=None):
        status = self.codex_oauth_status(codex_auth_path=codex_auth_path)
        if status['ready']:
            return status
        if status['state'] == 'expired':
            raise ValueError('codex_oauth_session_expired')
        if status['state'] == 'invalid':
            raise ValueError('codex_oauth_session_invalid')
        raise ValueError('codex_oauth_login_required')

    def status(self):
        try:
            return {'configured': self._configured(self._read())}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {'configured': False}

    def configure(self, value, *, codex_auth_path=None):
        required_keys = {'model', 'provider', 'credential', 'workspace'}
        allowed_keys = required_keys | {'auth_mode'}
        if not isinstance(value, dict) or not required_keys.issubset(value) or set(value) - allowed_keys:
            raise ValueError('invalid_configuration_fields')
        for name in ('model', 'provider', 'workspace'):
            v = value[name]
            if not isinstance(v, str) or not v.strip() or len(v) > 4096 or '\x00' in v or '\n' in v or '\r' in v:
                raise ValueError('invalid_' + name)
        cred = value['credential']
        if not isinstance(cred, str) or len(cred) > 4096 or '\x00' in cred or '\n' in cred or '\r' in cred:
            raise ValueError('invalid_credential')
        chosen_provider = value['provider'].strip()
        is_oauth = chosen_provider in OAUTH_PROVIDERS
        auth_mode_raw = value.get('auth_mode')
        if auth_mode_raw is not None:
            if not isinstance(auth_mode_raw, str) or auth_mode_raw.strip() not in ('oauth', 'api_key'):
                raise ValueError('invalid_auth_mode')
            auth_mode = auth_mode_raw.strip()
        else:
            auth_mode = 'oauth' if is_oauth else 'api_key'
        if is_oauth:
            if auth_mode != 'oauth':
                raise ValueError('oauth_provider_requires_oauth_auth_mode')
            if cred.strip():
                raise ValueError('oauth_provider_forbids_api_key_credential')
        else:
            if auth_mode == 'oauth':
                raise ValueError('oauth_unsupported_for_provider')
            if not cred.strip():
                raise ValueError('invalid_credential')
        workspace = Path(value['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir():
            raise ValueError('workspace_must_be_directory')
        if is_oauth:
            self._require_codex_oauth_ready(codex_auth_path=codex_auth_path)
        lock_path = self.root / '.onboarding.lock'
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                data = self._read()
            except (json.JSONDecodeError, UnicodeDecodeError):
                # Preserve the original damaged private file before replacement.
                backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
                os.link(self.path, backup, follow_symlinks=False)
                data = {'version': 1}
            if self._configured(data):
                raise ValueError('configuration_already_started')
            if any(data.get(k) for k in ('model', 'provider', 'provider_key_file', 'workspace')):
                backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
                os.link(self.path, backup, follow_symlinks=False)
            key = None
            try:
                if is_oauth:
                    data.update(model=value['model'].strip(), provider=chosen_provider,
                                auth_mode='oauth', provider_key_file='', workspace=str(workspace),
                                provider_route=dict(route_policy(chosen_provider, value['model'].strip()),
                                                    profiles=['default', 'ai-daily']))
                else:
                    # Unique private credential prevents overwriting an existing key. A crash
                    # before config replacement can leave an unreferenced file, never a false
                    # configured state; retry can create a new one safely.
                    key = self.root / 'authority' / ('provider-' + secrets.token_hex(16))
                    key_fd = os.open(str(key), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                    with os.fdopen(key_fd, 'w') as stream:
                        stream.write(cred)
                        stream.flush(); os.fsync(stream.fileno())
                    data.pop('auth_mode', None)
                    data.update(model=value['model'].strip(), provider=chosen_provider,
                                provider_key_file=str(key), workspace=str(workspace),
                                provider_route=dict(route_policy(chosen_provider, value['model'].strip()),
                                                    profiles=['default', 'ai-daily']))
                tmp = self.path.with_name('.' + self.path.name + '.' + secrets.token_hex(12))
                try:
                    cfg_fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(cfg_fd, 'w') as stream:
                        json.dump(data, stream, indent=2); stream.write('\n')
                        stream.flush(); os.fsync(stream.fileno())
                    os.replace(tmp, self.path)
                finally:
                    tmp.unlink(missing_ok=True)
            except BaseException:
                if key is not None:
                    key.unlink(missing_ok=True)
                raise
        finally:
            os.close(fd)
        return {'configured': True}

    def update(self, value, *, _migration=None, codex_auth_path=None):
        """Update a configured installation without modifying the running service."""
        required_keys = {'model', 'provider', 'credential', 'workspace'}
        allowed_keys = required_keys | {'auth_mode'}
        if not isinstance(value, dict) or not required_keys.issubset(value) or set(value) - allowed_keys:
            raise ValueError('invalid_configuration_fields')
        for name in ('model', 'provider', 'credential', 'workspace'):
            v = value[name]
            if not isinstance(v, str) or (name != 'credential' and not v.strip()) or len(v) > 4096 or any(c in v for c in '\x00\n\r'):
                raise ValueError('invalid_' + name)
        if value['credential'] and not value['credential'].strip():
            raise ValueError('invalid_credential')
        chosen_provider = value['provider'].strip()
        is_oauth = chosen_provider in OAUTH_PROVIDERS
        auth_mode_raw = value.get('auth_mode')
        if auth_mode_raw is not None:
            if not isinstance(auth_mode_raw, str) or auth_mode_raw.strip() not in ('oauth', 'api_key'):
                raise ValueError('invalid_auth_mode')
            auth_mode = auth_mode_raw.strip()
        else:
            auth_mode = 'oauth' if is_oauth else 'api_key'
        if is_oauth:
            if auth_mode != 'oauth':
                raise ValueError('oauth_provider_requires_oauth_auth_mode')
            if value['credential'].strip():
                raise ValueError('oauth_provider_forbids_api_key_credential')
        elif auth_mode == 'oauth':
            raise ValueError('oauth_unsupported_for_provider')
        workspace = Path(value['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir():
            raise ValueError('workspace_must_be_directory')
        if is_oauth:
            self._require_codex_oauth_ready(codex_auth_path=codex_auth_path)
        fd = os.open(str(self.root / '.onboarding.lock'), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            data = self._read()
            if not self._configured(data):
                raise ValueError('configuration_not_ready')
            if _migration is not None:
                expected, profiles, snapshot = _migration
                if data != snapshot or (data['provider'], data['model']) != expected:
                    raise ValueError('migration_source_changed')
            if not is_oauth:
                if chosen_provider != data['provider'] and not value['credential']:
                    raise ValueError('new_provider_credential_required')
                old_key = Path(data['provider_key_file']).expanduser() if data.get('provider_key_file') else None
                if not value['credential']:
                    if old_key is None:
                        raise ValueError('new_provider_credential_required')
                    keyfd = os.open(str(old_key), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
                    try:
                        st = os.fstat(keyfd)
                        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or not os.read(keyfd, 1):
                            raise ValueError('existing_credential_invalid')
                    finally:
                        os.close(keyfd)
            else:
                old_key = None
            backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
            os.link(self.path, backup, follow_symlinks=False)
            new_key = None
            try:
                if is_oauth:
                    data.update(model=value['model'].strip(), provider=chosen_provider,
                                workspace=str(workspace), auth_mode='oauth', provider_key_file='')
                else:
                    if value['credential']:
                        new_key = self.root / 'authority' / ('provider-' + secrets.token_hex(16))
                        keyfd = os.open(str(new_key), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                        with os.fdopen(keyfd, 'w') as stream:
                            stream.write(value['credential']); stream.flush(); os.fsync(stream.fileno())
                    data.pop('auth_mode', None)
                    data.update(model=value['model'].strip(), provider=chosen_provider,
                                workspace=str(workspace), provider_key_file=str(new_key or old_key))
                policy = route_policy(data['provider'], data['model'])
                if _migration is not None:
                    policy.update(profiles=profiles, migration=secrets.token_hex(16))
                elif isinstance(data.get('provider_route'), dict):
                    previous = data['provider_route']
                    policy['profiles'] = previous.get('profiles', policy['profiles'])
                    if previous.get('kind') == policy['kind'] and previous.get('migration'):
                        policy['migration'] = previous['migration']
                data['provider_route'] = policy
                tmp = self.path.with_name('.' + self.path.name + '.' + secrets.token_hex(12))
                try:
                    cfgfd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(cfgfd, 'w') as stream:
                        json.dump(data, stream, indent=2); stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
                    os.replace(tmp, self.path)
                finally:
                    tmp.unlink(missing_ok=True)
            except BaseException:
                if new_key is not None:
                    new_key.unlink(missing_ok=True)
                raise
        finally:
            os.close(fd)
        return {'configured': True, 'restart_required': True}

    def get_local_continuous_learning(self):
        """Return normalized MGRS 0.2 local continuous learning policy from config.json."""
        data = self._read()
        return normalize_local_continuous_learning_config(data.get('local_continuous_learning'))

    def set_local_continuous_learning(
        self,
        *,
        enabled,
        defer='auto',
        curator_enabled=None,
        creation_nudge_interval=None,
        granted_by='owner',
    ):
        """Explicitly enable/disable MGRS 0.2 local continuous learning in config.json."""
        if not isinstance(enabled, bool):
            raise ValueError('local_continuous_learning_enabled_bool_required')
        policy = normalize_local_continuous_learning_config({
            'enabled': enabled,
            'defer': defer,
            'curator_enabled': enabled if curator_enabled is None else curator_enabled,
            'creation_nudge_interval': creation_nudge_interval,
            'granted_by': granted_by if enabled else None,
            'granted_at': _utc_now_iso() if enabled else None,
        })
        lock_path = self.root / '.onboarding.lock'
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            data = self._read()
            if self.path.exists():
                backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
                os.link(self.path, backup, follow_symlinks=False)
            data['local_continuous_learning'] = dict(policy)
            raw = (json.dumps(data, indent=2) + '\n').encode('utf-8')
            self._atomic_private(self.path, raw)
        finally:
            os.close(fd)
        return dict(policy)


    def migrate_official(self, credential_file, expected_provider, expected_model, profiles):
        """Explicit approval of listed inherited profiles, with compare-before-write."""
        if not profiles or len(set(profiles)) != len(profiles) or 'default' not in profiles or set(profiles) - {'default', 'ai-daily'}:
            raise ValueError('migration_profiles_invalid')
        key_path = Path(credential_file).expanduser()
        st = key_path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError('private_credential_required')
        credential = key_path.read_text().rstrip('\r\n')
        if not credential.strip() or any(c in credential for c in '\x00\n\r'):
            raise ValueError('invalid_credential')
        data = self._read()
        policy = data.get('provider_route', {})
        if (data.get('provider'), data.get('model')) == (OFFICIAL_PROVIDER, OFFICIAL_MODEL) and policy.get('migration') and policy.get('profiles') == profiles:
            saved = Path(data['provider_key_file']).read_text().rstrip('\r\n')
            if credential == saved:
                return {'configured': True, 'restart_required': True, 'unchanged': True}
        return self.update(dict(provider=OFFICIAL_PROVIDER, model=OFFICIAL_MODEL,
                                credential=credential, workspace=data.get('workspace', '')),
                           _migration=((expected_provider, expected_model), profiles, data))

    def project_provider(self, config, key, bearer):
        """Reconcile owned route files. Unknown settings require explicit migration.

        Config is the durable intent. Every derived write is private, backed up,
        atomic and replayable after interruption. All conflicts are preflighted.
        """
        import re
        import yaml
        from dotenv import dotenv_values
        fd = os.open(str(self.root/'.onboarding.lock'), os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if self._read() != config:
                raise ValueError('provider_configuration_changed_retry')
            policy = config.get('provider_route', {'kind': 'byok', 'profiles': ['default']})
            if not isinstance(policy, dict):
                raise ValueError('managed_provider_policy_invalid')
            profiles = policy.get('profiles', [])
            if not isinstance(profiles, list) or not all(isinstance(name, str) for name in profiles):
                raise ValueError('managed_provider_profiles_invalid')
            if len(set(profiles)) != len(profiles) or 'default' not in profiles or set(profiles) - {'default', 'ai-daily'}:
                raise ValueError('managed_provider_profiles_invalid')
            official = policy.get('kind') == 'official'
            is_oauth_provider = config['provider'] in OAUTH_PROVIDERS
            if official and (config['provider'], config['model']) != (OFFICIAL_PROVIDER, OFFICIAL_MODEL):
                raise ValueError('official_provider_route_mismatch')
            if not bearer.strip() or (not is_oauth_provider and not (key or '').strip()):
                raise ValueError('provider_credentials_required')
            home = self.root/'hermes-home'
            # Validate all selected ancestors before any profile is written.
            self._private_profile_dir(home)
            for name in profiles:
                target = home if name == 'default' else home/'profiles'/name
                self._private_profile_dir(target)
                self._private_profile_dir(target/'mimi-provider-backups')
            pool_fingerprints = {}
            if official:
                for name in profiles:
                    target = home if name == 'default' else home/'profiles'/name
                    pool_fingerprints[name] = self._official_pool_fingerprints(target, key)
                if 'default' not in profiles:
                    self._official_pool_fingerprints(home, key)
            writes = []
            for name in profiles:
                target = home if name == 'default' else home/'profiles'/name
                path = target/'config.yaml'
                if path.is_symlink(): raise ValueError('profile_config_symlink_forbidden')
                prior = path.read_bytes() if path.exists() else None
                projection = yaml.safe_load(prior) if prior else {}
                if not isinstance(projection, dict): raise ValueError('native_config_object_required')
                marker = projection.get('mimi_provider_projection', {})
                if not isinstance(marker, dict):
                    raise ValueError('managed_provider_marker_invalid')
                approved = bool(policy.get('migration')) and marker.get('migration') != policy['migration']
                if official:
                    providers = projection.get('providers', {})
                    collisions = {alias for alias, entry in providers.items()
                                  if _official_name(alias) or (isinstance(entry, dict) and _official_name(entry.get('name')))} if isinstance(providers, dict) else set()
                    custom = projection.get('custom_providers', [])
                    custom_collisions = [entry for entry in custom if isinstance(entry, dict) and _official_name(entry.get('name'))] if isinstance(custom, list) else []
                    if (collisions or custom_collisions) and not approved:
                        raise ValueError('official_provider_alias_requires_migration:' + name)
                    if collisions:
                        projection['providers'] = {alias: entry for alias, entry in providers.items() if alias not in collisions}
                    if custom_collisions:
                        projection['custom_providers'] = [entry for entry in custom if entry not in custom_collisions]
                model = {'provider': config['provider'], 'default': config['model']}
                if official: model['base_url'] = OFFICIAL_ENDPOINT
                delegation = dict(provider=config['provider'], model=config['model'],
                                  fallback_providers=[], max_concurrent_children=1)
                if official: delegation['base_url'] = OFFICIAL_ENDPOINT
                desired = {'model': model}
                if official:
                    desired.update(delegation=delegation, fallback_providers=[])
                else:
                    delegation = projection.get('delegation', {})
                    if not isinstance(delegation, dict):
                        raise ValueError('delegation_object_required')
                    if marker.get('route', {}).get('delegation') == delegation:
                        # A product-owned child route follows a changed parent.
                        # Explicit child routes retain their independent choice.
                        delegation = {'max_concurrent_children': delegation.get('max_concurrent_children', 1)}
                    else:
                        delegation = dict(delegation)
                    delegation.setdefault('max_concurrent_children', 1)
                    capacity = delegation['max_concurrent_children']
                    if type(capacity) is not int or capacity <= 0:
                        raise ValueError('finite_delegation_capacity_required')
                    desired['delegation'] = delegation
                for field, value in desired.items():
                    current = projection.get(field)
                    owned = marker.get('route', {}).get(field)
                    if current is not None and current != value and current != owned and not approved:
                        # Top-level model has always been product-owned for BYOK.
                        if not (not official and (field == 'delegation' or (name == 'default' and field == 'model'))):
                            raise ValueError('unmanaged_provider_route_requires_migration:' + name + ':' + field)
                    projection[field] = value
                env_path = target/'.env'
                if env_path.is_symlink(): raise ValueError('profile_env_symlink_forbidden')
                env_before = env_path.read_bytes() if env_path.exists() else None
                if env_before is not None:
                    st = env_path.stat()
                    if st.st_uid != os.getuid() or st.st_mode & 0o077:
                        raise ValueError('private_profile_env_required')
                values = dotenv_values(env_path) if env_before is not None else {}
                is_oauth = config['provider'] in OAUTH_PROVIDERS
                if is_oauth:
                    required = {'API_SERVER_KEY': bearer, 'HERMES_INFERENCE_PROVIDER': config['provider']}
                else:
                    required = {'API_SERVER_KEY': bearer, PROVIDER_KEYS[config['provider']]: key}
                if official:
                    required.update(DEEPSEEK_BASE_URL=OFFICIAL_ENDPOINT, HERMES_INFERENCE_PROVIDER=OFFICIAL_PROVIDER)
                    # Generic endpoint overrides can outrank the selected provider.
                    for variable in ('OPENAI_BASE_URL', 'OPENROUTER_BASE_URL', 'API_BASE_URL'):
                        if variable in values: required[variable] = ''
                elif is_oauth:
                    for variable in ('DEEPSEEK_BASE_URL', 'OPENAI_BASE_URL', 'OPENROUTER_BASE_URL', 'API_BASE_URL'):
                        current = values.get(variable)
                        if current is not None and marker.get('env', {}).get(variable) == hashlib.sha256(current.encode()).hexdigest():
                            required[variable] = ''
                else:
                    for variable in ('DEEPSEEK_BASE_URL', 'HERMES_INFERENCE_PROVIDER'):
                        current = values.get(variable)
                        if current is not None and marker.get('env', {}).get(variable) == hashlib.sha256(current.encode()).hexdigest():
                            required[variable] = ''
                env_text = env_before.decode() if env_before is not None else ''
                fingerprints = {}
                for variable, value in required.items():
                    current = values.get(variable)
                    digest = hashlib.sha256((current or '').encode()).hexdigest()
                    if current is not None and current != value and marker.get('env', {}).get(variable) != digest and not approved:
                        raise ValueError('profile_env_credential_conflict:' + name + ':' + variable)
                    env_text = re.sub(r'(?m)^(?:export[ \t]+)?' + re.escape(variable) + r'[ \t]*=.*(?:\n|$)', '', env_text)
                    env_text += ('\n' if env_text and not env_text.endswith('\n') else '') + variable + '=' + json.dumps(value) + '\n'
                    fingerprints[variable] = hashlib.sha256(value.encode()).hexdigest()
                projection['mimi_provider_projection'] = dict(route=desired, env=fingerprints,
                                                              migration=policy.get('migration'),
                                                              pool_fingerprints=pool_fingerprints.get(name, []),
                                                              harness_backend=resolve_harness_backend(config))
                if isinstance(config.get('model_roles'), dict) and config['model_roles']:
                    projection['model_roles'] = normalize_model_roles_projection(
                        config['model_roles'],
                        fallback_provider=config.get('provider'),
                        fallback_model=config.get('model'),
                    )
                writes.extend([(env_path, env_before, env_text.encode()),
                               (path, prior, (json.dumps(projection, indent=2)+'\n').encode())])
            for path, before, after in writes:
                if before == after: continue
                if before is not None:
                    backup = path.parent/'mimi-provider-backups'
                    self._private_profile_dir(backup)
                    saved = backup/(path.name + '-' + hashlib.sha256(before).hexdigest())
                    if not saved.exists():
                        self._atomic_private(saved, before)
                self._atomic_private(path, after)
            return profiles
        finally:
            os.close(fd)

    def _private_profile_dir(self, path):
        """Check each owned ancestor without resolving links outside the state."""
        relative = path.relative_to(self.root)
        if '..' in relative.parts:
            raise ValueError('private_profile_directory_required')
        info = self.root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('private_profile_directory_required:' + str(self.root))
        current = self.root
        for part in relative.parts:
            current = current/part
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                pass
            info = current.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('private_profile_directory_required:' + str(current))

    def _official_pool_fingerprints(self, home, key):
        """Accept only native env references backed by an existing managed route.

        Native persists a truncated SHA256 reference, then rehydrates it from
        the profile dotenv on load. Preserve auth state and native status fields.
        """
        from dotenv import dotenv_values
        import yaml
        auth_path = home/'auth.json'
        if not auth_path.exists() and not auth_path.is_symlink():
            return []
        info = auth_path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('private_profile_auth_required')
        auth = json.loads(auth_path.read_text())
        entries = auth.get('credential_pool', {}).get('deepseek', [])
        if not entries:
            return []
        error = 'official_credential_pool_requires_operator_resolution'
        config_path, env_path = home/'config.yaml', home/'.env'
        if config_path.is_symlink() or env_path.is_symlink() or not config_path.is_file() or not env_path.is_file():
            raise ValueError(error)
        projection = yaml.safe_load(config_path.read_text())
        marker = projection.get('mimi_provider_projection', {})
        model = marker.get('route', {}).get('model', {})
        values = dotenv_values(env_path)
        owned = marker.get('env', {}).get('DEEPSEEK_API_KEY')
        current = hashlib.sha256((values.get('DEEPSEEK_API_KEY') or '').encode()).hexdigest()
        new = hashlib.sha256(key.encode()).hexdigest()
        if (model != {'provider': OFFICIAL_PROVIDER, 'default': OFFICIAL_MODEL, 'base_url': OFFICIAL_ENDPOINT}
                or projection.get('model') != model or values.get('DEEPSEEK_BASE_URL', '').rstrip('/') != OFFICIAL_ENDPOINT
                or not owned or current not in (owned, new)):
            raise ValueError(error)
        trusted = {'sha256:' + owned[:16], 'sha256:' + new[:16]}
        trusted.update(marker.get('pool_fingerprints', []))
        if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
            raise ValueError(error)
        entry = entries[0]
        if (entry.get('source') != 'env:DEEPSEEK_API_KEY' or entry.get('auth_type') != 'api_key'
                or str(entry.get('base_url', '')).rstrip('/') != OFFICIAL_ENDPOINT
                or any(entry.get(field) for field in ('refresh_token', 'agent_key', 'api_key'))
                or (entry.get('inference_base_url') and str(entry['inference_base_url']).rstrip('/') != OFFICIAL_ENDPOINT)):
            raise ValueError(error)
        token = entry.get('access_token')
        fingerprint = entry.get('secret_fingerprint')
        if token:
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            if token_hash not in (owned, new):
                raise ValueError(error)
            fingerprint = 'sha256:' + token_hash[:16]
        if fingerprint not in trusted:
            raise ValueError(error)
        return [fingerprint]

    @staticmethod
    def _atomic_private(path, data):
        tmp = path.with_name('.' + path.name + '.' + secrets.token_hex(12))
        try:
            fd = os.open(str(tmp), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as out:
                out.write(data); out.flush(); os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


# --- BZ02: First-Run Service Mode, Environment Probe, Offline BYOK & Lossless Switching ---

SERVICE_MODES = ('official_t0', 'byok', 'self_hosted')
HOST_MODES = ('local', 'remote')

SERVICE_MODE_CATALOG = (
    {
        'service_mode': 'official_t0',
        'label': '使用秘秘官方服务',
        'host_modes': ['local', 'remote'],
        'requires_invite_code': False,
        'requires_official_account': True,
        'is_commercial': True,
        'disclosure': '官方T0付费服务',
    },
    {
        'service_mode': 'byok',
        'label': '使用自己的模型',
        'host_modes': ['local', 'remote'],
        'requires_invite_code': False,
        'requires_official_account': False,
        'is_commercial': False,
        'supports_offline_local': True,
    },
    {
        'service_mode': 'self_hosted',
        'label': '连接自部署秘秘',
        'host_modes': ['remote'],
        'requires_invite_code': False,
        'requires_official_account': False,
        'is_commercial': False,
        'supports_offline_local': False,
    },
)


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


class FirstRunFlow:
    """BZ02 first-run service picker, environment/security probe, offline BYOK & lossless route switcher."""

    SCHEMA = 'mimi-first-run-flow/1'

    def __init__(self, state_root, *, official_services_store=None):
        self.root = Path(state_root)
        self.root.mkdir(parents=True, exist_ok=True)
        st = self.root.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise ValueError('state_root_must_be_private_and_owned')
        if st.st_mode & 0o077:
            os.chmod(self.root, 0o700)
        self.root = self.root.resolve(strict=True)
        self.state_path = self.root / 'first_run_flow.json'
        self._official_store = official_services_store
        self._lock = threading.RLock()
        self._state = self._default_state()
        if self.state_path.exists():
            self._load_locked()
        else:
            self._persist_locked()

    @classmethod
    def _default_state(cls):
        return {
            'schema': cls.SCHEMA,
            'configured': False,
            'active_route': None,
            'skipped_optional_steps': {'imports': True, 'mcp': True, 'memory': True},
            'requires_engineering_path': False,
            'last_probe': None,
            'task_ids': [],
            'history_refs': [],
            'local_entitlements': ['byok_local', 'self_hosted_remote'],
            'local_continuous_learning': normalize_local_continuous_learning_config(None),
            'auth_state': {
                'official_logged_in': False,
                'official_status': 'logged_out',
                'has_balance_or_quota': False,
                'local_device_paired': True,
            },
            'route_history': [],
            'updated_at': _utc_now_iso(),
        }

    def _load_locked(self):
        st = self.state_path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or (st.st_mode & 0o077):
            raise ValueError('private_first_run_state_required')
        loaded = json.loads(self.state_path.read_text(encoding='utf-8'))
        if not isinstance(loaded, dict) or loaded.get('schema') != self.SCHEMA:
            raise ValueError('unsupported_first_run_schema')
        base = self._default_state()
        base.update(loaded)
        self._state = base

    def _persist_locked(self):
        self._state['updated_at'] = _utc_now_iso()
        raw = (json.dumps(self._state, indent=2, sort_keys=True, ensure_ascii=False) + '\n').encode('utf-8')
        Onboarding._atomic_private(self.state_path, raw)

    def _read_official_presentation(self):
        if self._official_store is not None:
            return self._official_store.get_surface_presentation(
                'first_run_service_picker',
                existing_t0_user=(self._state.get('active_route') or {}).get('service_mode') == 'official_t0',
            )
        official_json = self.root / 'official_services.json'
        if official_json.is_file():
            try:
                from .official_services import OfficialServicesConfigStore
                store = OfficialServicesConfigStore(self.root)
                return store.get_surface_presentation(
                    'first_run_service_picker',
                    existing_t0_user=(self._state.get('active_route') or {}).get('service_mode') == 'official_t0',
                )
            except Exception:
                pass
        return {
            'surface': 'first_run_service_picker',
            'allowed': True,
            'show_official_t0_promo': True,
            'pure_mode_enabled': False,
        }

    def get_options(self):
        """Return first-run service choices, respecting OfficialServicesConfigStore / Pure mode."""
        with self._lock:
            pres = self._read_official_presentation()
            show_promo = bool(pres.get('show_official_t0_promo', True))
            options = []
            for entry in SERVICE_MODE_CATALOG:
                item = dict(entry)
                if item['service_mode'] == 'official_t0':
                    item['recommended'] = show_promo
                    item['promo_visible'] = show_promo
                else:
                    item['recommended'] = True
                    item['promo_visible'] = False
                options.append(item)
            return {
                'options': options,
                'requires_engineering_path': False,
                'invite_code_required_for_byok': False,
                'invite_code_required_for_self_hosted': False,
                'pure_mode_enabled': bool(pres.get('pure_mode_enabled', False)),
            }

    def probe_environment(
        self,
        *,
        central_network_reachable=True,
        local_model_endpoint_reachable=True,
        remote_host_reachable=False,
        remote_security_verified=False,
        probe_callback=None,
    ):
        """Automatically probe configuration, connectivity, and security boundaries."""
        if probe_callback is not None:
            custom = dict(probe_callback())
            central_network_reachable = bool(custom.get('central_network_reachable', central_network_reachable))
            local_model_endpoint_reachable = bool(
                custom.get('local_model_endpoint_reachable', local_model_endpoint_reachable)
            )
            remote_host_reachable = bool(custom.get('remote_host_reachable', remote_host_reachable))
            remote_security_verified = bool(custom.get('remote_security_verified', remote_security_verified))

        st = self.root.lstat()
        state_root_private = bool(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and (st.st_mode & 0o077) == 0)
        with self._lock:
            active = self._state.get('active_route') or {}
            has_local_byok = (
                active.get('service_mode') == 'byok' and active.get('host_mode') == 'local'
            ) or (self.root / 'config.json').is_file()
            probe = {
                'state_root_private': state_root_private,
                'requires_engineering_path': False,
                'central_network_reachable': bool(central_network_reachable),
                'local_model_endpoint_reachable': bool(local_model_endpoint_reachable),
                'remote_host_reachable': bool(remote_host_reachable),
                'remote_security_verified': bool(remote_security_verified),
                'offline_local_byok_allowed': bool(local_model_endpoint_reachable or has_local_byok),
                'offline_official_t0_bypass_allowed': False,
                'probed_at': _utc_now_iso(),
            }
            self._state['last_probe'] = probe
            self._persist_locked()
            return dict(probe)

    def select_mode(
        self,
        service_mode,
        host_mode=None,
        *,
        provider=None,
        model=None,
        workspace=None,
        remote_endpoint=None,
        has_official_account=False,
        has_official_balance_or_quota=False,
        skip_optional_imports=True,
        skip_mcp=True,
        skip_memory=True,
        invite_code=None,
    ):
        """Select first-run service and host mode without requiring invite codes or engineering paths."""
        if service_mode not in SERVICE_MODES:
            raise ValueError(f'unsupported_service_mode:{service_mode}')
        resolved_host = host_mode or ('remote' if service_mode == 'self_hosted' else 'local')
        if resolved_host not in HOST_MODES:
            raise ValueError(f'unsupported_host_mode:{resolved_host}')
        if service_mode == 'self_hosted' and resolved_host != 'remote':
            raise ValueError('self_hosted_requires_remote_host')
        if service_mode == 'self_hosted' and (not isinstance(remote_endpoint, str) or not remote_endpoint.strip()):
            raise ValueError('self_hosted_remote_endpoint_required')

        if workspace is None:
            ws_path = self.root / 'workspace'
            ws_path.mkdir(mode=0o700, exist_ok=True)
        else:
            ws_path = Path(workspace).expanduser().resolve(strict=True)
            if not ws_path.is_dir():
                raise ValueError('workspace_must_be_directory')

        if service_mode == 'official_t0':
            eff_provider = OFFICIAL_PROVIDER
            eff_model = OFFICIAL_MODEL
            ready = bool(has_official_account and has_official_balance_or_quota)
            status = 'ready' if ready else 'auth_or_quota_required'
        elif service_mode == 'byok':
            eff_provider = (provider or 'openai').strip()
            eff_model = (model or 'gpt-4o-mini').strip()
            ready = True
            status = 'ready'
        else:
            eff_provider = (provider or 'self_hosted').strip()
            eff_model = (model or 'custom').strip()
            ready = True
            status = 'ready'

        route = {
            'service_mode': service_mode,
            'host_mode': resolved_host,
            'provider': eff_provider,
            'model': eff_model,
            'workspace': str(ws_path),
            'remote_endpoint': remote_endpoint.strip() if isinstance(remote_endpoint, str) and remote_endpoint.strip() else None,
        }

        with self._lock:
            self._state['configured'] = ready
            self._state['active_route'] = route
            self._state['skipped_optional_steps'] = {
                'imports': bool(skip_optional_imports),
                'mcp': bool(skip_mcp),
                'memory': bool(skip_memory),
            }
            self._state['auth_state']['official_logged_in'] = bool(has_official_account)
            self._state['auth_state']['official_status'] = 'logged_in' if has_official_account else 'logged_out'
            self._state['auth_state']['has_balance_or_quota'] = bool(has_official_balance_or_quota)
            self._state['route_history'].append({**route, 'at': _utc_now_iso()})
            self._persist_locked()

        return {
            'status': status,
            'configured': ready,
            'route': dict(route),
            'invite_code_used': invite_code,
            'invite_code_required': False,
            'requires_engineering_path': False,
            'skipped_optional_steps': dict(self._state['skipped_optional_steps']),
        }

    def can_run_offline(self):
        """Determine whether the configured route can operate without central network."""
        with self._lock:
            route = self._state.get('active_route')
            if not route:
                return {'allowed': False, 'reason': 'not_configured', 'bypasses_commercial_quota': False}
            if route['service_mode'] == 'official_t0':
                return {
                    'allowed': False,
                    'reason': 'offline_cannot_bypass_official_t0_quota',
                    'bypasses_commercial_quota': False,
                }
            if route['host_mode'] == 'remote':
                return {
                    'allowed': False,
                    'reason': 'remote_host_requires_connectivity',
                    'bypasses_commercial_quota': False,
                }
            return {
                'allowed': True,
                'service_mode': route['service_mode'],
                'host_mode': route['host_mode'],
                'bypasses_commercial_quota': False,
            }

    def record_task_and_history(self, *, task_id=None, history_ref=None, local_entitlement=None):
        """Attach task IDs, history references, or local entitlements to verify lossless transitions."""
        with self._lock:
            if task_id and task_id not in self._state['task_ids']:
                self._state['task_ids'].append(task_id)
            if history_ref and history_ref not in self._state['history_refs']:
                self._state['history_refs'].append(history_ref)
            if local_entitlement and local_entitlement not in self._state['local_entitlements']:
                self._state['local_entitlements'].append(local_entitlement)
            self._persist_locked()
            return self.get_state_snapshot()

    def on_official_auth_event(self, event):
        """Handle official account login/logout/failure/recovery without affecting local entitlements."""
        if event not in ('login', 'logout', 'auth_failed', 'recovered'):
            raise ValueError(f'unsupported_auth_event:{event}')
        with self._lock:
            auth = self._state['auth_state']
            if event in ('login', 'recovered'):
                auth['official_logged_in'] = True
                auth['official_status'] = 'logged_in'
            elif event == 'logout':
                auth['official_logged_in'] = False
                auth['official_status'] = 'logged_out'
            elif event == 'auth_failed':
                auth['official_logged_in'] = False
                auth['official_status'] = 'auth_failed'
            # Local entitlements, tasks, and history are NEVER cleared on official auth changes.
            self._persist_locked()
            return self.get_state_snapshot()

    def switch_route(
        self,
        *,
        service_mode=None,
        host_mode=None,
        provider=None,
        model=None,
        remote_endpoint=None,
        explicit_user_confirmation=False,
    ):
        """Losslessly switch model or host mode; NEVER silently switches to paid Official T0."""
        with self._lock:
            current = self._state.get('active_route')
            if not current:
                raise ValueError('first_run_mode_not_selected')
            target_service = service_mode or current['service_mode']
            if target_service not in SERVICE_MODES:
                raise ValueError(f'unsupported_service_mode:{target_service}')
            target_host = host_mode or ('remote' if target_service == 'self_hosted' else current['host_mode'])
            if target_host not in HOST_MODES:
                raise ValueError(f'unsupported_host_mode:{target_host}')
            if target_service == 'self_hosted' and target_host != 'remote':
                raise ValueError('self_hosted_requires_remote_host')

            target_provider = (provider or current['provider']).strip()
            target_model = (model or current['model']).strip()
            entering_official_t0 = (
                (current['service_mode'] != 'official_t0' and target_service == 'official_t0')
                or (
                    current['service_mode'] != 'official_t0'
                    and target_provider == OFFICIAL_PROVIDER
                    and target_model == OFFICIAL_MODEL
                )
            )
            if entering_official_t0 and not explicit_user_confirmation:
                raise ValueError('explicit_user_confirmation_required_for_paid_official_t0')

            if target_service == 'official_t0':
                target_provider = OFFICIAL_PROVIDER
                target_model = OFFICIAL_MODEL

            updated = {
                'service_mode': target_service,
                'host_mode': target_host,
                'provider': target_provider,
                'model': target_model,
                'workspace': current['workspace'],
                'remote_endpoint': (
                    remote_endpoint.strip()
                    if isinstance(remote_endpoint, str) and remote_endpoint.strip()
                    else current.get('remote_endpoint')
                ),
            }
            self._state['active_route'] = updated
            self._state['route_history'].append({**updated, 'at': _utc_now_iso()})
            self._persist_locked()
            return {
                'route': dict(updated),
                'task_ids_preserved': list(self._state['task_ids']),
                'history_refs_preserved': list(self._state['history_refs']),
                'local_entitlements_preserved': list(self._state['local_entitlements']),
                'auth_state': dict(self._state['auth_state']),
            }

    def get_post_setup_migration_shortcut(self):
        """Return first-run Import & Migration shortcut ONLY AFTER model & execution env config."""
        with self._lock:
            configured = bool(self._state.get('configured'))
            route = self._state.get('active_route') or {}
            has_model = bool(route.get('provider') and route.get('model'))
            has_env = bool(route.get('host_mode') and route.get('workspace'))
            available = configured and has_model and has_env
            return {
                'available': available,
                'reason': None if available else 'model_and_environment_configuration_required',
                'label': '导入与迁移',
                'label_en': 'Import and Migration',
                'subtitle': 'ChatGPT、Claude、Gemini 及其他智能体',
                'subtitle_en': 'ChatGPT, Claude, Gemini and other agents',
                'canonical_route': 'settings.personalization.import_and_migration',
                'component': 'personal_migration',
            }

    def get_local_continuous_learning(self):
        with self._lock:
            return normalize_local_continuous_learning_config(self._state.get('local_continuous_learning'))

    def set_local_continuous_learning(
        self,
        *,
        enabled,
        defer='auto',
        curator_enabled=None,
        creation_nudge_interval=None,
        granted_by='owner',
    ):
        """Explicit opt-in/opt-out grant toggle for MGRS 0.2 local continuous learning."""
        if not isinstance(enabled, bool):
            raise ValueError('local_continuous_learning_enabled_bool_required')
        policy = normalize_local_continuous_learning_config({
            'enabled': enabled,
            'defer': defer,
            'curator_enabled': enabled if curator_enabled is None else curator_enabled,
            'creation_nudge_interval': creation_nudge_interval,
            'granted_by': granted_by if enabled else None,
            'granted_at': _utc_now_iso() if enabled else None,
        })
        with self._lock:
            self._state['local_continuous_learning'] = dict(policy)
            self._persist_locked()
            return dict(policy)

    def get_state_snapshot(self):
        with self._lock:
            return json.loads(json.dumps(self._state))

