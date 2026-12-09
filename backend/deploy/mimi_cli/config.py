"""Strict desired JSON and revision-CAS writes of owned config projections."""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate_json_key')
        result[key] = value
    return result


def safe_path(path):
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('absolute_path_required')
    # Darwin's system /tmp alias is not a user-controlled profile symlink.
    # Normalize only this known OS alias; all user path symlinks still refuse.
    if sys.platform == 'darwin' and path.parts[:2] == ('/', 'tmp'):
        path = Path('/private/tmp').joinpath(*path.parts[2:])
    if '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('unsafe_path')
    return path


def load_config(path):
    path = safe_path(path)
    if not path.is_file():
        raise ValueError('config_missing_or_nonregular')
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=_unique)


def _text(value):
    return isinstance(value, str) and value == value.strip() and bool(value) and not any(ord(c) < 32 for c in value)


def _keys(value, required, optional=()):
    if not isinstance(value, dict) or not set(required) <= set(value) or set(value) - set(required) - set(optional):
        raise ValueError('config_fields_invalid')


def _ref(value):
    _keys(value, ('file', 'key'))
    if not _text(value['file']) or not _text(value['key']):
        raise ValueError('credential_reference_invalid')
    # Only validate the declared reference, never open credentials or ambient HOME.
    if not Path(value['file']).is_absolute() or '..' in Path(value['file']).parts:
        raise ValueError('credential_reference_invalid')


def validate_config(value):
    _keys(value, ('version', 'profile', 'timezone', 'model', 'lark', 'google_accounts',
                  'memory', 'search_backend', 'packs'))
    if type(value['version']) is not int or value['version'] != 1:
        raise ValueError('config_version_unsupported')
    profile = value['profile']
    if not isinstance(profile, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', profile):
        raise ValueError('profile_invalid')
    if not _text(value['timezone']):
        raise ValueError('timezone_invalid')
    try:
        ZoneInfo(value['timezone'])
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError('timezone_invalid') from exc
    model = value['model']
    _keys(model, ('provider', 'model', 'credential_ref'))
    if not _text(model['provider']) or not _text(model['model']):
        raise ValueError('provider_configuration_invalid')
    _ref(model['credential_ref'])
    lark = value['lark']
    _keys(lark, ('enabled',), ('credential_ref',))
    if type(lark['enabled']) is not bool or lark['enabled'] != ('credential_ref' in lark):
        raise ValueError('lark_reference_invalid')
    if lark['enabled']:
        _ref(lark['credential_ref'])
    accounts = value['google_accounts']
    if not isinstance(accounts, list):
        raise ValueError('google_accounts_invalid')
    ids = set()
    for account in accounts:
        _keys(account, ('id', 'credential_ref', 'metadata_ref', 'required_scopes'))
        if not _text(account['id']) or account['id'] in ids:
            raise ValueError('google_account_id_invalid')
        ids.add(account['id'])
        _ref(account['credential_ref'])
        if not _text(account['metadata_ref']) or not Path(account['metadata_ref']).is_absolute():
            raise ValueError('oauth_metadata_reference_invalid')
        scopes = account['required_scopes']
        if not isinstance(scopes, list) or not scopes or not all(_text(s) for s in scopes) or len(set(scopes)) != len(scopes):
            raise ValueError('oauth_scopes_invalid')
    memory = value['memory']
    _keys(memory, ('owner_ref', 'owner_user_id', 'bindings'))
    if not _text(memory['owner_ref']) or not _text(memory['owner_user_id']):
        raise ValueError('host_identity_invalid')
    bindings = memory['bindings']
    if not isinstance(bindings, dict) or not bindings:
        raise ValueError('memory_mappings_required')
    seen = set()
    for selector, grant in bindings.items():
        _keys(grant, ('scope', 'read', 'write'))
        scope = grant['scope']
        if not _text(selector) or len(selector) > 256 or not _text(scope):
            raise ValueError('memory_mapping_invalid')
        if scope != 'work:'+profile and not (scope.startswith('shared:') and scope[7:] and not any(c.isspace() for c in scope)):
            raise ValueError('memory_scope_invalid')
        if scope in seen or type(grant['read']) is not bool or type(grant['write']) is not bool or not (grant['read'] or grant['write']):
            raise ValueError('memory_grants_invalid')
        seen.add(scope)
    if not any(g['read'] for g in bindings.values()):
        raise ValueError('memory_read_scope_required')
    if not _text(value['search_backend']):
        raise ValueError('search_backend_invalid')
    packs = value['packs']
    if not isinstance(packs, list) or not all(isinstance(p, str) and re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', p) for p in packs) or len(set(packs)) != len(packs):
        raise ValueError('packs_invalid')
    return copy.deepcopy(value)


def revision(path):
    path = safe_path(path)
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError('projection_nonregular')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _merge(existing, patch, replace_objects):
    result = copy.deepcopy(existing)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict) and key not in replace_objects:
            result[key] = _merge(result[key], value, replace_objects)
        else:
            result[key] = copy.deepcopy(value)
    return result


def write_bytes(path, data, *, expected_revision, mode=0o600):
    """Cooperating writers serialize; revision checked under lock and before replace."""
    path = safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = safe_path(path.with_name('.'+path.name+'.lock'))
    descriptor = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'a+b') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if revision(path) != expected_revision:
            raise ValueError('projection_revision_conflict')
        if path.exists() and path.read_bytes() == data:
            if stat.S_IMODE(path.stat().st_mode) != mode:
                os.chmod(path, mode)
            return False
        fd, temp = tempfile.mkstemp(prefix='.'+path.name+'.tmp-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as output:
                os.fchmod(output.fileno(), mode)
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            if revision(path) != expected_revision:
                raise ValueError('projection_revision_conflict')
            os.replace(temp, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    return True


def write_projection(path, patch, *, expected_revision, replace_objects=()):
    path = safe_path(path)
    existing = load_config(path) if path.exists() else {}
    if not isinstance(existing, dict) or not isinstance(patch, dict):
        raise ValueError('projection_object_required')
    # Snapshot revision check prevents merging a stale caller's patch into a newer file.
    if revision(path) != expected_revision:
        raise ValueError('projection_revision_conflict')
    merged = _merge(existing, patch, replace_objects)
    data = (json.dumps(merged, sort_keys=True, ensure_ascii=False, indent=2)+'\n').encode()
    return write_bytes(path, data, expected_revision=expected_revision)


def projections(root, config):
    root = safe_path(root)
    config = validate_config(config)
    profile = config['profile']
    home = root/'profiles'/profile
    grants = config['memory']['bindings']
    # Native prompt budget priority is case-sensitive lexical selector order.
    read = [grants[s]['scope'] for s in sorted(grants) if grants[s]['read']]
    write = [grants[s]['scope'] for s in sorted(grants) if grants[s]['write']]
    binding = dict(owner_ref=config['memory']['owner_ref'], owner_user_id=config['memory']['owner_user_id'],
                   profile=profile, home=str(home), read_scopes=read, write_scopes=write)
    transport = dict(socket_path=str(root/'run/host.sock'), selectors={
        g['scope']: dict(selector=s, read=g['read'], write=g['write']) for s, g in grants.items()})
    server = {'memory_bindings': {s: dict(owner_ref=binding['owner_ref'], **g) for s, g in grants.items()}}
    hermes = {k: copy.deepcopy(config[k]) for k in ('profile', 'timezone', 'model')}
    hermes['memory'] = {'provider': 'mimi_memory'}
    # JSON is a YAML subset understood by the pinned native Hermes reader.
    # No YAML dependency, credential resolving or existing native YAML rewriting.
    native = {'timezone': config['timezone'],
              'model': {'provider': config['model']['provider'], 'default': config['model']['model']},
              'memory': {'provider': 'mimi_memory'}}
    return {
        root/'config/desired.json': (config, tuple(config)),
        root/'config/hermes-projection.json': (hermes, ()),
        root/'config/core-memory.json': (server, ('memory_bindings',)),
        home/'mimi_memory.json': (binding, tuple(binding)),
        home/'mimi_memory_transport.json': (transport, ('selectors',)),
        home/'config.yaml': (native, ()),
    }


DEFAULT_PROVIDER = 'deepseek'
DEFAULT_MODEL = 'deepseek-flash'
DEFAULT_BASE_URL = 'https://api.deepseek.com/v1'
PROVIDER_ENV_KEYS = {
    'deepseek': 'DEEPSEEK_API_KEY',
    'openrouter': 'OPENROUTER_API_KEY',
    'openai': 'OPENAI_API_KEY',
    'anthropic': 'ANTHROPIC_API_KEY',
    'google': 'GEMINI_API_KEY',
}
PROVIDER_DEFAULT_ENDPOINTS = {
    'deepseek': DEFAULT_BASE_URL,
    'openrouter': 'https://openrouter.ai/api/v1',
    'openai': 'https://api.openai.com/v1',
    'anthropic': 'https://api.anthropic.com/v1',
    'google': 'https://generativelanguage.googleapis.com/v1beta/openai',
}


class MissingCredentialError(ValueError):
    """Explicit missing-credential error; never invent or synthesize keys."""


def _read_private_credential(path_str):
    path = Path(path_str).expanduser()
    try:
        info = path.lstat()
    except OSError as exc:
        raise MissingCredentialError('provider_credential_file_missing') from exc
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
        raise ValueError('private_credential_file_required')
    value = path.read_text(encoding='utf-8').strip()
    if not value:
        raise MissingCredentialError('provider_credential_empty')
    return value


def resolve_provider_config(config_data=None, *, provider=None, model=None,
                            credential_file=None, base_url=None, env=None):
    """Resolve provider/model/credential with DeepSeek default and BYOK preservation.

    Never invents or falls back to synthetic credentials when missing.
    """
    env_map = os.environ if env is None else env
    cfg = config_data if isinstance(config_data, dict) else {}
    resolved_provider = (provider or cfg.get('provider') or DEFAULT_PROVIDER).strip().lower()
    if resolved_provider not in PROVIDER_ENV_KEYS:
        raise ValueError('unsupported_provider:' + resolved_provider)
    if model:
        resolved_model = model.strip()
    elif provider and provider.strip().lower() != cfg.get('provider'):
        resolved_model = DEFAULT_MODEL if resolved_provider == DEFAULT_PROVIDER else ''
    else:
        resolved_model = str(cfg.get('model') or '').strip()
    if not resolved_model:
        if resolved_provider == DEFAULT_PROVIDER:
            resolved_model = DEFAULT_MODEL
        else:
            raise ValueError('model_required_for_provider:' + resolved_provider)

    env_var = PROVIDER_ENV_KEYS[resolved_provider]
    key_file = credential_file or (cfg.get('provider_key_file') if not provider or provider.strip().lower() == cfg.get('provider') else None)
    api_key = None
    credential_source = None
    if key_file:
        api_key = _read_private_credential(key_file)
        credential_source = 'file'
    elif isinstance(env_map.get(env_var), str) and env_map[env_var].strip():
        api_key = env_map[env_var].strip()
        credential_source = 'env'
    else:
        raise MissingCredentialError(f'missing_provider_credential:{env_var}')

    route_kind = cfg.get('provider_route', {}).get('kind') if isinstance(cfg.get('provider_route'), dict) else None
    if credential_source == 'env' or credential_file:
        billing_mode = 'byok'
    elif route_kind == 'hosted':
        billing_mode = 'hosted'
    elif route_kind in ('official', 'byok'):
        billing_mode = 'byok'
    else:
        billing_mode = 'unknown'

    resolved_base_url = base_url or env_map.get('DEEPSEEK_BASE_URL' if resolved_provider == 'deepseek' else '') or PROVIDER_DEFAULT_ENDPOINTS[resolved_provider]
    return {
        'provider': resolved_provider,
        'model': resolved_model,
        'api_key': api_key,
        'env_var': env_var,
        'base_url': resolved_base_url,
        'billing_mode': billing_mode,
        'credential_source': credential_source,
    }
