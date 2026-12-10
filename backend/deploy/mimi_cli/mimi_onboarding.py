"""Private, one-time provider configuration for a Mimi-owned state directory.

The HTTP host is responsible for authentication and same-origin checks before
calling this module. The provider credential is never returned to that host.
"""
import hashlib
import fcntl
import json
import os
from pathlib import Path
import secrets
import stat


OFFICIAL_PROVIDER = 'deepseek'
OFFICIAL_MODEL = 'deepseek-flash'
OFFICIAL_ENDPOINT = 'https://api.deepseek.com/v1'
PROVIDER_KEYS = {'openrouter': 'OPENROUTER_API_KEY', 'openai': 'OPENAI_API_KEY',
                 'anthropic': 'ANTHROPIC_API_KEY', 'deepseek': 'DEEPSEEK_API_KEY',
                 'google': 'GEMINI_API_KEY'}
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


def route_policy(provider, model):
    official = provider == OFFICIAL_PROVIDER and model == OFFICIAL_MODEL
    return {'kind': 'official' if official else 'byok',
            'profiles': ['default', 'ai-daily'] if official else ['default']}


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
                   ('model', 'provider', 'provider_key_file', 'workspace')):
            return False
        key = Path(data['provider_key_file']).expanduser()
        workspace = Path(data['workspace']).expanduser()
        try:
            st = key.lstat()
            return (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                    and not st.st_mode & 0o077 and bool(key.read_text().strip()) and workspace.is_dir())
        except OSError:
            return False

    def status(self):
        try:
            return {'configured': self._configured(self._read())}
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {'configured': False}

    def configure(self, value):
        if not isinstance(value, dict) or set(value) != {'model', 'provider', 'credential', 'workspace'}:
            raise ValueError('invalid_configuration_fields')
        for name in ('model', 'provider', 'credential', 'workspace'):
            v = value[name]
            if not isinstance(v, str) or not v.strip() or len(v) > 4096 or '\x00' in v or '\n' in v or '\r' in v:
                raise ValueError('invalid_' + name)
        workspace = Path(value['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir():
            raise ValueError('workspace_must_be_directory')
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
            # Unique private credential prevents overwriting an existing key. A crash
            # before config replacement can leave an unreferenced file, never a false
            # configured state; retry can create a new one safely.
            key = self.root / 'authority' / ('provider-' + secrets.token_hex(16))
            key_fd = os.open(str(key), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            try:
                with os.fdopen(key_fd, 'w') as stream:
                    stream.write(value['credential'])
                    stream.flush(); os.fsync(stream.fileno())
                data.update(model=value['model'].strip(), provider=value['provider'].strip(),
                            provider_key_file=str(key), workspace=str(workspace),
                            provider_route=dict(route_policy(value['provider'].strip(), value['model'].strip()),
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
                key.unlink(missing_ok=True)
                raise
        finally:
            os.close(fd)
        return {'configured': True}

    def update(self, value, *, _migration=None):
        """Update a configured installation without modifying the running service."""
        if not isinstance(value, dict) or set(value) != {'model', 'provider', 'credential', 'workspace'}:
            raise ValueError('invalid_configuration_fields')
        for name in ('model', 'provider', 'credential', 'workspace'):
            v = value[name]
            if not isinstance(v, str) or (name != 'credential' and not v.strip()) or len(v) > 4096 or any(c in v for c in '\x00\n\r'):
                raise ValueError('invalid_' + name)
        if value['credential'] and not value['credential'].strip():
            raise ValueError('invalid_credential')
        workspace = Path(value['workspace']).expanduser().resolve(strict=True)
        if not workspace.is_dir():
            raise ValueError('workspace_must_be_directory')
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
            if value['provider'].strip() != data['provider'] and not value['credential']:
                raise ValueError('new_provider_credential_required')
            old_key = Path(data['provider_key_file']).expanduser()
            if not value['credential']:
                keyfd = os.open(str(old_key), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
                try:
                    st = os.fstat(keyfd)
                    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or not os.read(keyfd, 1):
                        raise ValueError('existing_credential_invalid')
                finally:
                    os.close(keyfd)
            backup = self.path.with_name(self.path.name + '.recovery-' + secrets.token_hex(12))
            os.link(self.path, backup, follow_symlinks=False)
            new_key = None
            try:
                if value['credential']:
                    new_key = self.root / 'authority' / ('provider-' + secrets.token_hex(16))
                    keyfd = os.open(str(new_key), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                    with os.fdopen(keyfd, 'w') as stream:
                        stream.write(value['credential']); stream.flush(); os.fsync(stream.fileno())
                data.update(model=value['model'].strip(), provider=value['provider'].strip(),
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
            if official and (config['provider'], config['model']) != (OFFICIAL_PROVIDER, OFFICIAL_MODEL):
                raise ValueError('official_provider_route_mismatch')
            if not key.strip() or not bearer.strip():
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
                required = {'API_SERVER_KEY': bearer, PROVIDER_KEYS[config['provider']]: key}
                if official:
                    required.update(DEEPSEEK_BASE_URL=OFFICIAL_ENDPOINT, HERMES_INFERENCE_PROVIDER=OFFICIAL_PROVIDER)
                    # Generic endpoint overrides can outrank the selected provider.
                    for variable in ('OPENAI_BASE_URL', 'OPENROUTER_BASE_URL', 'API_BASE_URL'):
                        if variable in values: required[variable] = ''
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
                                                              pool_fingerprints=pool_fingerprints.get(name, []))
                backend_mode = resolve_harness_backend(config)
                if backend_mode != DEFAULT_HARNESS_BACKEND or 'harness_backend' in config:
                    projection['mimi_provider_projection']['harness_backend'] = backend_mode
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
