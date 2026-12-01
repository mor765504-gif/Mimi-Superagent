"""Trusted UI26 bindings to an already configured, patched native Hermes host.

Read configuration only from STATE_ROOT/live-config.json; secrets are files outside
source control. This factory does not start or alter a native Hermes installation.
"""
import asyncio
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import threading


def _config(state):
    path = state / 'live-config.json'
    if not path.is_file():
        raise ValueError('live_config_missing: create STATE_ROOT/live-config.json with principal, core_profile, browser_token_file, issuer_id, issuer_key_file, config_revision, bindings, profiles, core_turn_socket, native_lineage_socket and native_uid')
    return _validate_config(json.loads(path.read_text()))


def _validate_config(value):
    if not isinstance(value, dict):
        raise ValueError('live_config_object_required')
    required = ('principal', 'core_profile', 'browser_token_file', 'issuer_id',
                'issuer_key_file', 'config_revision', 'bindings', 'profiles',
                'core_turn_socket', 'native_lineage_socket', 'native_uid')
    missing = [name for name in required if name not in value]
    if missing:
        raise ValueError('live_config_missing_keys: ' + ', '.join(missing))
    for name in ('principal', 'core_profile', 'issuer_id', 'config_revision'):
        if not isinstance(value[name], str) or not value[name]:
            raise ValueError('live_config_invalid: ' + name)
    if type(value['native_uid']) is not int or value['native_uid'] < 0:
        raise ValueError('live_config_invalid: native_uid')
    for name in ('browser_token_file', 'issuer_key_file', 'core_turn_socket', 'native_lineage_socket'):
        if not isinstance(value[name], str) or not Path(value[name]).is_absolute():
            raise ValueError('live_config_absolute_path_required: ' + name)
    if (not isinstance(value['bindings'], dict) or not value['bindings']
            or any(k not in ('mimi', 'a3') or v != {'mimi': 'default', 'a3': 'maint'}[k]
                   for k, v in value['bindings'].items())):
        raise ValueError('live_config_bindings_require_mimi_default_or_a3_maint')
    if not isinstance(value['profiles'], dict) or not {'default', 'ai-daily'} <= value['profiles'].keys():
        raise ValueError('live_config_profiles_required: default, ai-daily')
    return value


def _secret(path, minimum):
    p = Path(path)
    if not p.is_file():
        raise ValueError('live_secret_file_missing: ' + str(p))
    if p.stat().st_mode & 0o077:
        raise ValueError('live_secret_file_must_be_private: ' + str(p))
    data = p.read_bytes().rstrip(b'\r\n')
    if len(data) < minimum:
        raise ValueError('live_secret_file_too_short: ' + str(p))
    return data


def build(core_host, root, state_root, *, config=None, application_options=None, application_options_factory=None, current_identity=None):
    from server.features.target_role.hermes import HermesClient
    from server.shared.ui26_host import create_application
    from deploy.mimi_cli.ui26_profile_transport import ProfileTransport
    from deploy.mimi_cli.ui26_host import start_native_turn_bridge
    from deploy.hermes.ui26_native_turn import LineageVerifierPort

    # A product owner can supply its already validated private configuration and
    # concrete ports directly; the legacy launcher retains its file interface.
    cfg = _config(Path(state_root)) if config is None else _validate_config(config)
    options = dict(application_options or {})
    reserved = {'root', 'identity_for', 'verify_session', 'native_for', 'selectors',
                'feed_providers', 'profile_config'}
    if reserved.intersection(options):
        raise ValueError('live_factory_owned_application_option')
    token = _secret(cfg['browser_token_file'], 32)
    issuer_key = _secret(cfg['issuer_key_file'], 32)
    clients = {}
    for name, profile in cfg['profiles'].items():
        if not isinstance(profile, dict) or not isinstance(profile.get('origin'), str) or not isinstance(profile.get('bearer_file'), str) or not Path(profile['bearer_file']).is_absolute():
            raise ValueError('live_profile_requires_origin_and_absolute_bearer_file: ' + name)
        bearer = _secret(profile['bearer_file'], 16).decode('utf-8')
        clients[name] = HermesClient(profile['origin'], {'Authorization': 'Bearer ' + bearer})
    if set(cfg['bindings'].values()) - clients.keys():
        raise ValueError('live_binding_references_missing_profile')
    scope = (cfg['principal'], cfg['core_profile'])
    selector = 'live-owner'
    identity = {'authenticated': True, 'principal': scope[0], 'profile': scope[1],
                'allowed_seats': list(cfg['bindings'])}
    def verify(request):
        try:
            cookie = SimpleCookie(); cookie.load(request.headers.get('Cookie', ''))
            item = cookie.get('ui26_session')
            return selector if item and secrets.compare_digest(item.value.encode(), token) else None
        except (ValueError, TypeError):
            return None
    def identity_for(candidate):
        if candidate != selector:
            return None
        facts = dict(identity) if current_identity is None else current_identity(candidate)
        if not isinstance(facts, dict) or facts.get('authenticated') is not True or (facts.get('principal'), facts.get('profile')) != scope:
            return None
        return {**facts, 'allowed_seats': list(cfg['bindings'])}
    app_holder = {}
    def shared_current(candidate):
        app = app_holder.get('app')
        return app.services['ui26.identity_for'](candidate) if app is not None else identity_for(candidate)
    if application_options_factory is not None:
        extra = application_options_factory(shared_current)
        if not isinstance(extra, dict) or reserved.intersection(extra) or set(extra) & set(options):
            raise ValueError('live_factory_duplicate_or_reserved_option')
        options.update(extra)
    port = object()
    from deploy.hermes.ui26_connections_bridge import socket_path, BridgeError
    try:
        socket_path(cfg['native_lineage_socket'], owner_uids={cfg['native_uid']}, group_gid=cfg.get('socket_group_gid'), is_socket=True)
    except (OSError, ValueError, BridgeError) as error:
        raise ValueError('live_native_lineage_socket_unavailable: ' + cfg['native_lineage_socket']) from error
    verifier = LineageVerifierPort(path=cfg['native_lineage_socket'], native_uid=cfg['native_uid'], group_gid=cfg.get('socket_group_gid'))
    transport = ProfileTransport({scope: clients})
    audience = options.get('target_role', {}).get('native_invocation_audience')
    if audience is not None:
        authority, reference = options['tool_bindings'][scope]
        if (authority.identity(reference).principal, authority.identity(reference).profile) != scope:
            raise ValueError('live_invocation_scope_mismatch')
        transport = transport.with_invocation(reference, audience)
    from adapters.ai_daily.ui26_feed import AiDailyProvider
    feed_mode = cfg.get('ai_daily_feed', 'disabled')
    if feed_mode not in ('disabled', 'network'):
        raise ValueError('live_config_ai_daily_feed_must_be_disabled_or_network')
    feed_providers = {scope: {'ai_daily': AiDailyProvider.from_network()}} if feed_mode == 'network' else {}
    app = create_application(core_host, root=root, identity_for=identity_for, verify_session=verify,
        native_for=lambda _: None, selectors={scope: selector}, feed_providers=feed_providers,
        profile_config={'scopes': {scope: {'bindings': cfg['bindings'], 'config_revision': cfg['config_revision'],
             'native_port': port, 'clients': clients, 'issuer_id': cfg['issuer_id'], 'issuer_key': issuer_key}},
             'admission_transport': transport, 'lineage_verifier': verifier}, **options)
    app_holder['app'] = app
    def local_login(password):
        return isinstance(password, str) and secrets.compare_digest(password.encode('utf-8'), token)
    app.services['local_login'] = local_login
    def remote_identity_for(principal, profile):
        if (principal, profile) != scope:
            return None
        return shared_current(selector)
    def remote_principal(password):
        return shared_current(selector) if local_login(password) else None
    app.services['remote_principal'] = remote_principal
    app.services['remote_identity_for'] = remote_identity_for
    profiles = app.services['mimi_profiles']
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name='ui26-native-bridge', daemon=True)
    thread.start()
    try:
        bridge = asyncio.run_coroutine_threadsafe(start_native_turn_bridge(core_host,
            services=profiles.services, ports=profiles.ports, path=cfg['core_turn_socket'],
            gateway_uid=cfg['native_uid'], group_gid=cfg.get('socket_group_gid'),
            lineage_verifier=verifier), loop).result(timeout=15)
    except BaseException:
        loop.call_soon_threadsafe(loop.stop); thread.join(); loop.close()
        raise
    def cleanup():
        # Do not release Store ownership while the bridge still has in-flight writes.
        asyncio.run_coroutine_threadsafe(bridge.close(), loop).result()
        loop.call_soon_threadsafe(loop.stop); thread.join(); loop.close()
    return app, cleanup
