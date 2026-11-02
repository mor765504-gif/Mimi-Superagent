"""Test-only synchronous bootstrap for I0 c0_probe; no listener or provider call.

Import after C0 has isolated HOME/HERMES_HOME. Public selection only; the probe
owns prepared_secret_scope and supplies U08_C0_MODEL_KEY via its credential FD.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

STOP = Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED')
KEY_ENV = 'U08_C0_MODEL_KEY'
OUTPUT_TOKENS = 2048
TURN_SECONDS = 25


def stopped():
    if STOP.exists():
        raise RuntimeError('STOP_REQUESTED')


def selection_from_environment():
    """Read only explicitly named PUBLIC input, never host config or credentials."""
    raw = os.environ.get('U08_C0_SELECTION_JSON')
    path = os.environ.get('U08_C0_SELECTION_PATH')
    if bool(raw) == bool(path):
        raise ValueError('one_public_selection_input_required')
    if path:
        with Path(path).open('rb') as stream:
            raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError('public_selection_oversize')
    value = json.loads(raw)
    if not isinstance(value, dict) or set(value) != {'model', 'provider', 'base_url', 'context_length'}:
        raise ValueError('exact_public_selection_fields_required')
    for key in ('model', 'provider', 'base_url'):
        item = value[key]
        if not isinstance(item, str) or not item or len(item) > 512 or any(c.isspace() or ord(c) < 32 for c in item):
            raise ValueError('invalid_public_selection')
    if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{0,63}', value['provider']):
        raise ValueError('public_custom_transport_provider_id_required')
    url = urlsplit(value['base_url'])
    if (url.scheme not in ('http', 'https') or not url.hostname or url.username or url.password
            or url.query or url.fragment or '$' in value['base_url']):
        raise ValueError('public_endpoint_without_credentials_required')
    if type(value['context_length']) is not int or not 4096 <= value['context_length'] <= 2**24:
        raise ValueError('public_context_length_required')
    return value


class NativeAdmission:
    """Minimal sync adapter over native reservation, cap, turn lease and context.

    The native HTTP decorators require an HTTP request and async handler. U08's
    scorer instead owns AIAgent/close synchronously. Retain the native external
    work reservation across that entire lifetime (no false empty scope), use the
    native session lease on one owned loop, and bind native session ContextVars.
    This is a single-thread disposable host, not a reusable gateway scheduler.
    """
    def __init__(self, host, session_id, session_key, profile):
        from gateway.turn_lease import SessionTurnLeaseRegistry
        self.host, self.sid, self.key, self.profile = host, session_id, session_key, profile
        self.leases = SessionTurnLeaseRegistry()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.get_ident()
        self.closed = False
        self.entered = self.released = 0

    @contextmanager
    def __call__(self):
        from gateway.platforms.api_server import _reserve_pending_api_work, _api_agent_request_reservation
        from gateway.session_context import clear_session_vars
        stopped()
        if self.closed or threading.get_ident() != self.thread:
            raise RuntimeError('single_thread_native_probe_host_required')
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise RuntimeError('synchronous_probe_contract_required')
        if self.host._draining_response() is not None:
            raise RuntimeError('native_host_draining')
        with _reserve_pending_api_work(self.host) as reservation:
            token = _api_agent_request_reservation.set(reservation)
            lease = None
            session_tokens = None
            try:
                if self.host._concurrency_limited_response() is not None:
                    raise RuntimeError('native_host_concurrency_limited')
                lease = self.loop.run_until_complete(self.leases.acquire(
                    self.sid, owner_key=self.key, generation=self.entered + 1, timeout=1))
                if lease is None or self.host._draining_response() is not None:
                    raise RuntimeError('native_admission_refused')
                session_tokens = self.host._bind_api_server_session(
                    chat_id=self.sid, session_id=self.sid, session_key=self.key,
                    profile=self.profile, session_history_delivery='1')
                stopped()
                self.entered += 1
                yield
            finally:
                if session_tokens is not None:
                    clear_session_vars(session_tokens)
                if lease is not None:
                    if not self.leases.release(lease):
                        raise RuntimeError('native_lease_release_failed')
                    self.released += 1
                _api_agent_request_reservation.reset(token)

    def close(self):
        self.closed = True
        self.loop.close()
        if self.entered != self.released or self.host.active_agent_work_count() != 0:
            raise RuntimeError('native_lifetime_not_drained')


@contextmanager
def factory(*, artifact_dir):
    stopped()
    root = Path(artifact_dir).resolve()
    if (not root.is_dir() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077):
        raise ValueError('private_artifact_root_required')
    # These must be set BEFORE native imports, not patched after global caches load.
    for name, expected in (('HOME', root / 'home'), ('HERMES_HOME', root / 'hermes')):
        if Path(os.environ.get(name, '')).resolve() != expected:
            raise ValueError('supervisor_must_isolate_home_before_import')
    selection = selection_from_environment()
    from assisthub_core.store import Store
    from assisthub_core.preferences import CorePreferencesHost, PreferencesClient
    from adapters.ui26_connections import ConnectionService
    from deploy.mimi_cli.ui26_host import bind_connection_sources
    from gateway.config import PlatformConfig
    from gateway.platforms.api_server import APIServerAdapter
    from gateway.run import _profile_runtime_scope
    from hermes_cli.profiles import get_profile_dir
    from hermes_state import SessionDB

    sid, profile = 'synthetic-analysis', 'synthetic-profile'
    owner, key = 'synthetic-owner', 'synthetic-c0-native-key'
    identity = dict(authenticated=True, principal=owner, profile_id=profile,
                    profile={'timezone': 'UTC'}, allowed_sessions=[sid])
    home = get_profile_dir(profile).resolve()
    if home != root / 'hermes/profiles' / profile:
        raise ValueError('native_profile_resolution_mismatch')
    home.mkdir(parents=True, mode=0o700, exist_ok=False)
    # A named custom transport entry preserves public selection identity. The
    # runtime's canonical provider is custom for OpenAI-compatible transports.
    transport = dict(base_url=selection['base_url'], api_key_env=KEY_ENV,
                     transport='chat_completions', default_model=selection['model'],
                     extra_body={'max_tokens': OUTPUT_TOKENS},
                     request_timeout_seconds=TURN_SECONDS, stale_timeout_seconds=TURN_SECONDS)
    config = dict(model=dict(default=selection['model'], provider=selection['provider'],
                             context_length=selection['context_length']),
                  providers={selection['provider']: transport},
                  fallback_model=None, fallback_models=[],
                  agent=dict(max_turns=1, api_max_retries=1, auto_recovery_cycles=0,
                             run_budget_seconds=TURN_SECONDS, environment_probe=False,
                             intent_ack_continuation=False, empty_response_guard={'enabled': False}),
                  compression={'enabled': False}, memory={'memory_enabled': False},
                  auxiliary={'title_generation': {'enabled': False, 'model_upgrade_enabled': False}},
                  gateway={'api_server': {'max_concurrent_runs': 1}},
                  toolsets={'api_server': []})
    # Timeout lookup keys the canonical runtime provider, not the selected alias.
    config['providers'].setdefault('custom', dict(request_timeout_seconds=TURN_SECONDS,
                                                 stale_timeout_seconds=TURN_SECONDS))
    with (home / 'config.yaml').open('x') as stream:
        json.dump(config, stream)
    host = store = admission = None
    facts = dict(status='STARTED', native_listener_started=False, selected_runtime=selection,
                 output_tokens=OUTPUT_TOKENS, turn_seconds=TURN_SECONDS, api_max_retries=1)
    try:
        with _profile_runtime_scope(home, prepared_secret_scope={}):
            host = APIServerAdapter(PlatformConfig(enabled=True, extra={'model_name': 'synthetic-c0-api'}))
            db = host._ensure_session_db()
            if not isinstance(db, SessionDB):
                raise RuntimeError('actual_native_session_db_required')
            db.create_session(sid, 'api_server', user_id=owner, profile_name=profile,
                              session_key=key, model=selection['model'])
        store = Store(root / 'core.db', root / 'blobs')
        core = CorePreferencesHost(store, {'synthetic-selector': dict(principal=owner, profile=identity['profile'])})

        class CorePort:
            def call(self, operation, args):
                if operation != 'ui26_preferences':
                    raise ValueError('unexpected_core_operation')
                return core.call(args, privileged=True)

        preferences = PreferencesClient(CorePort(), {owner: 'synthetic-selector'})
        # Keep synthetic preference ON to exercise fake collect/follow receipts.
        scope = (owner, profile)
        sources = {}
        connections = ConnectionService(store, sources, {scope: {'bilibili': {'read', 'collect', 'follow'}}})
        store.conn.execute('INSERT INTO ui26_source_bindings VALUES(?,?,?,?,?,?)',
                           (*scope, 'bilibili', '17', 1, 1))
        installed = False

        class Lifecycle:
            def enabled(self):
                return not admission.closed

        def install(api):
            nonlocal installed
            from bili_api import BiliAPI
            if installed or not isinstance(api, BiliAPI):
                raise ValueError('one_probe_supplied_fake_api_required')
            sources.update(bind_connection_sources({scope: {'bilibili': dict(
                cookie_reader=lambda: 'SYNTHETIC', account_id=17, api=api, api_account_id=17,
                lifecycle=Lifecycle(), http=lambda *_: (200, dict(code=0, data=dict(isLogin=True, mid=17))))}}))
            installed = True

        admission = NativeAdmission(host, sid, key, profile)
        yield dict(store=store, preferences=preferences, services={'connections': connections},
                   bind_fake_bili=install, identity_provider=lambda: deepcopy(identity), api_host=host,
                   session_id=sid, gateway_session_key=key, configured_profile_home=home,
                   native_execution_scope=admission, confirmed_runtime_lock=True)
        facts['status'] = 'PASS'
    finally:
        # SessionDB is owned by the adapter's genuine cache and registry.
        try:
            if admission is not None:
                admission.close()
                facts.update(admissions=admission.entered, released=admission.released)
        finally:
            try:
                if host is not None:
                    asyncio.run(host.disconnect())
            finally:
                if store is not None:
                    store.close()
                facts['closed'] = True
                (root / 'factory-lifecycle.json').write_text(json.dumps(facts, indent=2) + '\n')
