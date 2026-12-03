"""Read-only, fresh local observations. Never infer OAuth or live provider success."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import stat
import sys

from .config import load_config, projections, safe_path, validate_config
from .payload import PLUGIN_FILES


def _check(state, reason, **facts):
    return dict(state=state, reason=reason, **facts)


def _credential(ref):
    # Existence only: never read a credential, resolve a key or call an auth endpoint.
    try:
        path = safe_path(ref['file'])
        return path.is_file()
    except (OSError, ValueError):
        return False


def _oauth(account, now):
    if not _credential(account['credential_ref']):
        return _check('missing', 'credential_reference_missing')
    try:
        path = safe_path(account['metadata_ref'])
        if not path.exists():
            return _check('missing', 'oauth_metadata_missing')
        metadata = load_config(account['metadata_ref'])
        if not isinstance(metadata, dict) or type(metadata.get('revoked')) is not bool:
            return _check('invalid', 'oauth_metadata_invalid')
        if metadata['revoked']:
            return _check('revoked', 'oauth_metadata_revoked')
        scopes = metadata.get('scopes')
        if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
            return _check('invalid', 'oauth_scope_metadata_invalid')
        if not set(account['required_scopes']) <= set(scopes):
            return _check('missing', 'oauth_required_scopes_missing')
        expiry = datetime.fromisoformat(metadata['expires_at'].replace('Z', '+00:00'))
        if expiry.tzinfo is None:
            return _check('invalid', 'oauth_expiry_timezone_missing')
        if expiry <= now:
            return _check('stale', 'oauth_metadata_expired')
        return _check('unverified', 'metadata_current_auth_not_exercised')
    except FileNotFoundError:
        return _check('missing', 'oauth_metadata_missing')
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return _check('invalid', 'oauth_metadata_invalid_or_missing')


def observe(root):
    now = datetime.now(timezone.utc)
    checks = {}
    try:
        root = safe_path(root)
        desired = root/'config/desired.json'
        if not desired.is_file():
            return dict(state='unknown', observed_at=now.isoformat(), checks={
                'config': _check('missing', 'installation_config_missing')})
        config = validate_config(load_config(desired))
        checks['config'] = _check('healthy', 'desired_config_valid')
    except (OSError, ValueError):
        return dict(state='degraded', observed_at=now.isoformat(), checks={
            'config': _check('invalid', 'installation_config_invalid')})

    try:
        from assisthub_core import contracts
        from assisthub_core.core_protocol import CoreClient
        from assisthub_core.memory_service import validate_memory_bindings
    except ModuleNotFoundError as exc:
        if exc.name != 'assisthub_core':
            raise
        # Module CLI in the checkout also works without ambient PYTHONPATH=core.
        # This is the current module's source namespace, never HOME discovery.
        checkout_core = Path(__file__).resolve().parents[2]/'core'
        if not (checkout_core/'assisthub_core').is_dir():
            raise
        sys.path.insert(0, str(checkout_core))
        from assisthub_core import contracts
        from assisthub_core.core_protocol import CoreClient
        from assisthub_core.memory_service import validate_memory_bindings
    from deploy.hermes.plugins.mimi_memory.core_port import read_binding, validate_socket_binding

    expected = projections(root, config)
    home = root/'profiles'/config['profile']
    mapping = None
    try:
        binding = read_binding(home)
        transport = validate_socket_binding(binding)
        server_config = load_config(root/'config/core-memory.json')
        if not isinstance(server_config, dict) or set(server_config) != {'memory_bindings'}:
            raise ValueError('server_envelope_invalid')
        mapping = validate_memory_bindings(server_config['memory_bindings'])
        if not mapping:
            raise ValueError('server_bindings_missing')
        for path in (root/'config/core-memory.json', home/'mimi_memory_transport.json'):
            if load_config(path) != expected[path][0]:
                raise ValueError('projection_drift')
        if binding != expected[home/'mimi_memory.json'][0]:
            raise ValueError('binding_drift')
        # These are trusted host files, not model authorization claims.
        for path in (root/'config/core-memory.json', home/'mimi_memory_transport.json', home/'mimi_memory.json'):
            if path.stat().st_mode & 0o077:
                raise ValueError('host_configuration_permissions_unsafe')
        checks['bindings'] = _check('healthy', 'host_and_profile_mapping_aligned')
    except (OSError, ValueError):
        mapping = None
        checks['bindings'] = _check('invalid', 'host_profile_mapping_missing_invalid_or_drifted')

    db = root/'data/core.sqlite3'
    if not db.exists():
        checks['database'] = _check('missing', 'database_missing')
    else:
        try:
            safe_path(db)
            # mode=ro does not create DB, migrate schema or take Store writer authority.
            with sqlite3.connect(db.as_uri()+'?mode=ro', uri=True, timeout=1) as conn:
                row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
            version = int(row[0]) if row else None
            checks['database'] = _check('healthy' if version == contracts.SCHEMA_VERSION else 'incompatible',
                                        'schema_meta_observed', schema_version=version,
                                        expected_schema_version=contracts.SCHEMA_VERSION)
        except (OSError, ValueError, sqlite3.Error):
            checks['database'] = _check('invalid', 'schema_unreadable')

    for key, name in (('socket', 'host.sock'), ('public_socket', 'core.sock')):
        path = root/'run'/name
        if not path.exists():
            checks[key] = _check('missing', 'socket_missing')
            continue
        try:
            safe_path(path)
            if not stat.S_ISSOCK(path.stat().st_mode):
                raise ValueError('not_socket')
            if path.stat().st_mode & (0o077 if key == 'socket' else 0o007):
                raise ValueError('socket_permissions_unsafe')
            result = CoreClient(path, timeout=1).ping()
            healthy = (result.get('schema_version') == contracts.SCHEMA_VERSION and result.get('contract_version') == '1.0')
            checks[key] = _check('healthy' if healthy else 'incompatible', 'fresh_core_ping',
                                 schema_version=result.get('schema_version'), contract_version=result.get('contract_version'))
        except Exception as exc:
            # No remote messages/exception text: those can carry private values.
            checks[key] = _check('unavailable', 'socket_probe_failed', error_type=type(exc).__name__)

    if mapping and checks.get('socket', {}).get('state') == 'healthy':
        for selector, grant in mapping.items():
            if not grant['read']:
                checks['memory:'+selector] = _check('unverified', 'write_only_grant_not_exercised')
                continue
            try:
                result = CoreClient(root/'run/host.sock', timeout=1).memory('get_memory_snapshot', selector=selector)
                if result.get('owner_ref') != grant['owner_ref'] or result.get('scope') != grant['scope']:
                    raise ValueError('snapshot_identity_mismatch')
                # Deliberately emit no memory facts/tombstones/revisions.
                checks['memory:'+selector] = _check('healthy', 'fresh_host_read_identity_matches')
            except Exception as exc:
                checks['memory:'+selector] = _check('unavailable', 'host_memory_probe_failed', error_type=type(exc).__name__)
    else:
        checks['memory'] = _check('unknown', 'host_mapping_or_socket_unavailable')

    provider = config['model']
    checks['provider'] = _check('unverified', 'credential_reference_present_provider_not_exercised') if _credential(provider['credential_ref']) else _check('missing', 'provider_credential_reference_missing')
    checks['lark'] = (_check('unverified', 'lark_credential_present_auth_not_exercised') if _credential(config['lark']['credential_ref']) else _check('missing', 'lark_credential_reference_missing')) if config['lark']['enabled'] else _check('disabled', 'lark_disabled')
    for account in config['google_accounts']:
        checks['google:'+account['id']] = _oauth(account, now)
    if not config['google_accounts']:
        checks['google'] = _check('disabled', 'no_google_accounts_configured')

    projection = root/'config/hermes-projection.json'
    try:
        value = load_config(projection)
        for key in ('profile', 'timezone', 'memory'):
            if value.get(key) != expected[projection][0][key]:
                raise ValueError('projection_drift')
        for key, wanted in config['model'].items():
            if value.get('model', {}).get(key) != wanted:
                raise ValueError('projection_drift')
        checks['hermes_projection'] = _check('healthy', 'owned_projection_aligned')
    except (OSError, ValueError, AttributeError):
        checks['hermes_projection'] = _check('invalid', 'owned_projection_missing_or_drifted')
    try:
        native = load_config(home/'config.yaml')
        wanted = expected[home/'config.yaml'][0]
        if (native.get('timezone') != wanted['timezone']
                or any(native.get('model', {}).get(k) != v for k, v in wanted['model'].items())
                or native.get('memory', {}).get('provider') != 'mimi_memory'):
            raise ValueError('native_projection_drift')
        if 'mimi_memory' in native.get('plugins', {}).get('disabled', []):
            raise ValueError('native_provider_disabled')
        if not all(safe_path(home/'plugins/mimi_memory'/name).is_file() for name in PLUGIN_FILES):
            checks['native_profile'] = _check('missing', 'installed_native_plugin_missing')
        else:
            checks['native_profile'] = _check('unverified', 'native_config_and_plugin_present_runtime_not_exercised')
    except (OSError, ValueError, AttributeError, TypeError):
        checks['native_profile'] = _check('invalid', 'native_config_missing_invalid_disabled_or_drifted')
    checks['payload'] = _check('healthy', 'installed_core_module_present') if safe_path(root/'app/core/assisthub_core/server.py').is_file() else _check('missing', 'installed_core_module_missing')
    checks['cua_driver'] = _observe_cua_driver_check(root)
    checks['linux_service'] = _check('unsupported' if sys.platform != 'linux' else 'unverified',
                                    'isolated_linux_install_service_gate_pending')
    checks['reader_rollout'] = _check('unverified', 'reader_first_response_1_1_rollout_not_observed')
    # Never use installation receipts or stale cached health as current service evidence.
    state = 'healthy' if all(c['state'] in ('healthy', 'disabled') for c in checks.values()) else 'degraded'
    return dict(state=state, observed_at=now.isoformat(), checks=checks)


def _observe_cua_driver_check(root):
    """Read-only Cua Driver & macOS TCC check; degrades cleanly if module isn't packaged yet."""
    try:
        from .cua_driver_bundle import diagnose_cua_driver
    except ModuleNotFoundError:
        return _check('unverified', 'cua_driver_bundle_module_not_packaged')
    try:
        diag = diagnose_cua_driver(mimi_root=root, probe_mcp=False, run_driver_doctor=False)
    except Exception as exc:
        return _check('unavailable', 'cua_driver_probe_failed', error_type=type(exc).__name__)
    perms = diag.get('permissions') if isinstance(diag.get('permissions'), dict) else {}
    return _check(
        diag.get('state', 'unknown'),
        diag.get('reason', 'cua_driver_unknown'),
        platform_key=diag.get('platform_key'),
        support_tier=diag.get('support_tier'),
        pinned_version=diag.get('pinned_version'),
        installed_version=diag.get('installed_version'),
        binary=(diag.get('resolution') or {}).get('binary'),
        resolution_source=(diag.get('resolution') or {}).get('source'),
        accessibility=perms.get('accessibility'),
        screen_recording=perms.get('screen_recording'),
        recovery=diag.get('recovery') or [],
    )


def observe_cua_driver(root, *, probe_mcp=True, run_driver_doctor=True):
    """Detailed read-only Cua Driver + macOS TCC diagnosis with guided recovery."""
    from .cua_driver_bundle import diagnose_cua_driver
    return diagnose_cua_driver(
        mimi_root=safe_path(root),
        probe_mcp=probe_mcp,
        run_driver_doctor=run_driver_doctor,
    )
