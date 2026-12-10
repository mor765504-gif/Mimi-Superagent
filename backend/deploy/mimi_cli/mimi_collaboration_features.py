"""Owned, on-demand browser host; integration does not mint meeting grants.

The host's authorization callback must verify current owner/session authority on
*every* call. The browser is a session-specific native WPE context in Lima. All effects use the same C-B authority.
"""
import asyncio
import base64
import struct
import threading
import uuid

from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService, BrowserHostError
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from assisthub_core import enterprise_contracts as cb


class OwnedBrowser:
    def __init__(self, authorize, *, instance_name='mimi-v18-guest', state_dir=None,
                 timeout=65, _backend_factory=None):
        import re
        from pathlib import Path
        from deploy.mimi_cli.mimi_environment import EnvironmentRegistry
        if not callable(authorize):
            raise ValueError('trusted_authorizer_required')
        if type(instance_name) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,62}', instance_name):
            raise ValueError('invalid_lima_instance_name')
        self.authorize, self.instance_name = authorize, instance_name
        self._backend_factory = _backend_factory
        self._host_id = uuid.uuid4().hex
        # Each host owns its registry file; concurrent hosts never overwrite it.
        registry_path = Path(state_dir) / self._host_id / 'environments.json' if state_dir is not None else None
        self.registry = EnvironmentRegistry(state_path=registry_path)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name='mimi-browser', daemon=True)
        self.thread.start()
        ready = threading.Event()
        self.loop.call_soon_threadsafe(ready.set)
        if not ready.wait(timeout):
            raise RuntimeError('browser_loop_unavailable')
        self.service = BrowserHostService(self.loop, authorize, timeout=timeout)
        self._lock = threading.RLock()
        self._map_preview_lock = threading.Lock()
        self._scopes = {}
        self._failed_cleanup = set()
        self._cleaned = set()
        self._closed = self._closing = False
        self.timeout = timeout

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(self.timeout)

    async def _start(self, scope):
        from adapters.browser_runtime.engine import BrowserEnvironmentBinding
        from adapters.browser_runtime.wpe_driver import WPENativeDriver
        principal, profile, session_id = scope
        self.service._authorize(scope)
        if self._backend_factory is None:
            from adapters.browser_runtime.lima_webdriver import LimaWebDriverBackend
            backend = LimaWebDriverBackend(instance_name=self.instance_name)
        else:
            backend = self._backend_factory()
        attempt = uuid.uuid4().hex
        directory = '/tmp/mimi-browser/' + self._host_id + '/' + attempt
        env = self.registry.create(kind='vm', provider='lima', os_name='linux', arch='arm64',
            session_id=session_id, node_id='node:lima-' + self.instance_name,
            workspace_root=directory, handoff_dir=directory + '/downloads',
            provider_ref=self.instance_name, capabilities=['browser'], lease_ttl_seconds=None)
        # The descriptor is a launch input. Registry readiness is committed only
        # after the native backend has completed its real prepare handshake.
        descriptor = BrowserEnvironmentBinding(env.environment_id, env.node_id, session_id,
            env.lease_id, 'vm', 'lima', env.os, env.arch, ('browser',), 'ready',
            directory, directory + '/downloads')
        engine = None
        try:
            engine = WPENativeDriver(environment=descriptor, backend=backend, session_id=session_id,
                profile_dir=directory + '/profile', downloads_dir=directory + '/downloads',
                viewport={'width':1366, 'height':900}, wpe_platform='headless',
                require_real_backend=self._backend_factory is None)
            await engine.start()
            if not engine.is_ready():
                raise RuntimeError('browser_not_ready')
            self.service._authorize(scope)
            self.registry.ready(env.environment_id)
            self.registry.connect(env.environment_id, session_id=session_id)
            token = lambda: 'opaque:' + uuid.uuid4().hex
            identity = token()
            ref = dict(customer_domain=token(), identity=identity, profile_ref=token(),
                       runtime_instance=token(), generation=1, control_owner=identity)
            authority = AtomicSessionAuthority(ref, engine, cb.validate_cb_operational_request,
                                               cb.validate_cb_result, cb.CB_VERSION)
            bound = BoundBrowserSession(engine, authority, ref, cb.validate_cb_operational_request,
                                        cb.validate_cb_result)
            async def cleanup():
                await engine.close()
                self.registry.stop(env.environment_id)
                self.registry.destroy(env.environment_id)
                self._cleaned.add(scope)
            await self.service.register(principal=principal, profile=profile, session_id=session_id,
                reference=ref, bound=bound, authority=authority, viewport={'width':1366,'height':900},
                close_callback=cleanup, environment=descriptor)
            return ref, authority
        except BaseException:
            self.registry.mark_error(env.environment_id, 'browser_start_failed')
            try:
                if engine is not None:
                    await engine.close()
                else:
                    await backend.close()
            except BaseException:
                # Unconfirmed cleanup fences this attempt permanently.
                with self._lock:
                    self._failed_cleanup.add(scope)
                raise
            self.registry.destroy(env.environment_id)
            raise

    def _ensure(self, scope):
        with self._lock:
            if self._closed or self._closing:
                raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
            future = self._scopes.get(scope)
            if future is None:
                future = asyncio.run_coroutine_threadsafe(self._start(scope), self.loop)
                self._scopes[scope] = future
        # Never hold a thread lock while waiting for the owner loop.
        try:
            return future.result(self.timeout)
        except Exception:
            with self._lock:
                if future.done() and scope not in self._failed_cleanup and self._scopes.get(scope) is future:
                    self._scopes.pop(scope)
            raise BrowserHostError(503, 'BROWSER_UNKNOWN') from None

    def call(self, operation, payload, identity):
        if operation in ('context', 'open'):
            # Strict host validation and current authorization precede allocation.
            self.service.call('context', payload, identity)
            scope = (identity['principal'], identity['profile'], payload['session_id'])
            try:
                self._ensure(scope)
            except BrowserHostError:
                if operation == 'open':
                    raise
                return dict(version='browser-ui/1', session_id=scope[2], availability='paused')
        return self.service.call(operation, payload, identity)

    def exec_browser_action(self, principal, profile, session_id, operation, payload, *, action_id=None, idempotency_key=None):
        """Narrow agent API; all effects share the registered authority and fence."""
        if operation not in ('navigate', 'click', 'key', 'type_text', 'scroll', 'screenshot', 'observe'):
            raise BrowserHostError(400, 'BROWSER_BAD_REQUEST')
        scope = (principal, profile, session_id)
        self.service.call('context', {'session_id':session_id},
                          dict(authenticated=True, principal=principal, profile=profile))
        item = self._ensure(scope)
        ticket = {'timed_out':threading.Event(), 'binding':None}
        async def perform():
            binding = self.service._bindings.get(scope)
            if binding is None:
                raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
            self.service._attach(ticket, binding)
            current = await item[1].query()
            return await self.service.agent_call(
                principal=principal,
                profile=profile,
                session_id=session_id,
                reference=current['session'],
                operation=operation,
                payload=payload,
                action_id=action_id,
                idempotency_key=idempotency_key,
            )
        future = asyncio.run_coroutine_threadsafe(perform(), self.loop)
        from concurrent.futures import TimeoutError
        try:
            return future.result(self.timeout)
        except TimeoutError:
            ticket['timed_out'].set()
            binding = ticket['binding']
            if binding is not None:
                with binding['uncertainty_guard']:
                    binding['uncertainty_seq'] += 1
                    binding['uncertain'].set()
            raise BrowserHostError(503, 'BROWSER_UNKNOWN') from None

    def navigate(self, principal, profile, session_id, url):
        return self.exec_browser_action(principal, profile, session_id, 'navigate', {'url':url})

    def map_preview(self, *, url, viewport, auth, session_id=None):
        """Render an isolated stateless map preview without touching active chat browser tabs or handoff."""
        if self._closed or self._closing:
            raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
        if not isinstance(auth, dict) or auth.get('authenticated') is not True:
            raise BrowserHostError(401, 'AUTH_REQUIRED')
        principal = auth.get('principal')
        profile = auth.get('profile')
        if not isinstance(principal, str) or not principal or not isinstance(profile, str) or not profile:
            raise BrowserHostError(401, 'AUTH_REQUIRED')
        if session_id is not None:
            self.service._authorize((principal, profile, session_id))
        else:
            allowed = auth.get('allowed_sessions')
            if isinstance(allowed, (list, tuple)) and allowed:
                if not any(isinstance(s, str) and s and self.authorize(principal=principal, profile=profile, session_id=s) for s in allowed):
                    raise BrowserHostError(403, 'BROWSER_DENIED')
            elif not self.authorize(principal=principal, profile=profile, session_id=''):
                raise BrowserHostError(403, 'BROWSER_DENIED')
        if (not isinstance(viewport, dict) or set(viewport) != {'width', 'height'}
                or type(viewport['width']) is not int or type(viewport['height']) is not int
                or not 1 <= viewport['width'] <= 2048 or not 1 <= viewport['height'] <= 1536):
            raise BrowserHostError(400, 'BROWSER_BAD_REQUEST')
        w, h = viewport['width'], viewport['height']
        if not isinstance(url, str) or not url.startswith('https://'):
            raise BrowserHostError(400, 'BROWSER_BAD_REQUEST')

        async def _capture_preview():
            if self._backend_factory is None:
                from adapters.browser_runtime.lima_webdriver import LimaWebDriverBackend
                backend = LimaWebDriverBackend(instance_name=self.instance_name)
            else:
                backend = self._backend_factory()
            from adapters.browser_runtime.wpe_driver import WPENativeDriver
            preview_sid = f'map-preview-{uuid.uuid4().hex[:12]}'
            driver = WPENativeDriver(
                environment=None,
                backend=backend,
                session_id=preview_sid,
                viewport={'width': w, 'height': h},
                wpe_platform='headless',
                require_real_backend=self._backend_factory is None,
            )
            try:
                await driver.start()
                await driver.navigate(url)
                if self._backend_factory is None:
                    await asyncio.sleep(6.0)
                actual_url = await driver.current_url()
                raw_png = await driver.screenshot()
                return raw_png, actual_url
            finally:
                await driver.close()

        with self._map_preview_lock:
            if self._closed or self._closing:
                raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
            future = asyncio.run_coroutine_threadsafe(_capture_preview(), self.loop)
            try:
                raw_png, actual_url = future.result(self.timeout)
            except Exception:
                future.cancel()
                raise BrowserHostError(503, 'BROWSER_UNAVAILABLE') from None

        if (not isinstance(raw_png, (bytes, bytearray))
                or not (24 <= len(raw_png) <= 4194304)
                or raw_png[:8] != b'\x89PNG\r\n\x1a\n'
                or raw_png[8:16] != b'\x00\x00\x00\rIHDR'
                or struct.unpack('>II', raw_png[16:24]) != (w, h)):
            raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
        return {
            'frame': {
                'mime': 'image/png',
                'data_base64': base64.b64encode(bytes(raw_png)).decode('ascii'),
                'width': w,
                'height': h,
            },
            'final_url': actual_url,
        }

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closing = True
            futures = list(self._scopes.items())
        for scope, future in futures:
            try:
                future.result(self.timeout)
            except Exception:
                if not future.done() or scope in self._failed_cleanup:
                    raise RuntimeError('browser_cleanup_unknown') from None
        cleanup_error = None
        try:
            self._run(self.service.shutdown())
        except Exception as exc:
            # Unknown input outcomes remain errors even after process cleanup.
            # Reap the owner loop only when every registered cleanup confirmed.
            if any(scope not in self._cleaned for scope in self.service._bindings):
                raise
            cleanup_error = exc
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(self.timeout)
        if self.thread.is_alive():
            raise RuntimeError('browser_cleanup_unknown')
        self.loop.close()
        self._closed = True
        if cleanup_error is not None:
            raise cleanup_error


class _CurrentMeetingSelectors(dict):
    """Resolve the currently held selector after every source renewal."""
    def __init__(self, owner):
        super().__init__({(owner.principal, owner.profile): 'live-owner'})
        self.owner = owner

    def get(self, key, default=None):
        if key != (self.owner.principal, self.owner.profile):
            return default
        return self.owner._select(self.owner._identity())


def meeting_options(enterprise, *, audio=None):
    """Options for an already-bound MimiEnterprise; no grant creation occurs.

    Caller must install and renew the exact grants from a trusted user operation.
    Optional audio is the existing meeting-audio call(operation, args, auth) port.
    """
    if enterprise.core is None or enterprise.app is None:
        raise ValueError('bound_enterprise_required')
    if audio is not None and not callable(getattr(audio, 'call', None)):
        raise ValueError('invalid_audio_port')
    services = {'enterprise_meetings': {'client':enterprise.client,
                'selectors': _CurrentMeetingSelectors(enterprise)}}
    if audio is not None:
        services['meeting_audio'] = audio
    return services


class PreparedMinutes:
    """Prepare model output outside Core's effect fence; commit via MinutesService.

    provider(snapshot) is a trusted configured model callable, not request data.
    A live authorized transcript read is required both before and after it runs.
    Core independently rechecks the current grant and exact revision at commit.
    """
    def __init__(self, enterprise, provider):
        if not callable(provider):
            raise ValueError('minutes_provider_required')
        self.enterprise, self.provider = enterprise, provider
        self._prepared = {}
        self._lock = threading.RLock()

    @staticmethod
    def _key(snapshot):
        import hashlib, json
        return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True,
            separators=(',', ':')).encode()).hexdigest()

    def prepare(self, auth, transcript_id, revision):
        from copy import deepcopy
        if type(transcript_id) is not str or not transcript_id or transcript_id != transcript_id.strip() or type(revision) is not int or revision < 1:
            raise ValueError('invalid_minutes_request')
        owner = self.enterprise
        def read():
            from datetime import datetime, timezone
            from assisthub_core.enterprise_auth.policy import Policy
            from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
            selector = owner._select(auth)
            with owner.bindings.session_context(selector) as context:
                if context is None:
                    raise PermissionError('meeting_source_unavailable')
                source, binding = context
                check = CurrentPolicyProjection(source, binding, Policy, lambda: datetime.now(timezone.utc))
                if not (check('enterprise_meetings', 'get_minutes', 'execute') and
                        check('transcript', transcript_id, 'read') and
                        check('transcript', transcript_id, 'write')):
                    raise PermissionError('minutes_preparation_denied')
            result = owner.client.call('enterprise_meetings', dict(selector=selector,
                operation='load_transcript', args={'transcript_id': transcript_id}))
            snapshot = result['payload']
            if snapshot['transcript_id'] != transcript_id or snapshot['revision'] != revision:
                raise ValueError('minutes_snapshot_changed')
            return snapshot
        snapshot = read()
        output = self.provider(deepcopy(snapshot))
        output = validate_minutes_output(snapshot, output)
        if read() != snapshot:
            raise ValueError('minutes_snapshot_changed')
        with self._lock:
            if len(self._prepared) >= 64 and self._key(snapshot) not in self._prepared:
                raise RuntimeError('minutes_preparation_capacity')
            self._prepared[self._key(snapshot)] = deepcopy(output)
        return {'transcript_id': transcript_id, 'revision': revision, 'prepared': True}

    def __call__(self, snapshot):
        from copy import deepcopy
        with self._lock:
            output = self._prepared.get(self._key(snapshot))
            if output is None:
                raise RuntimeError('minutes_preparation_required')
            return deepcopy(output)


def validate_minutes_output(snapshot, output):
    """Validate untrusted model JSON and grounded segment references."""
    from copy import deepcopy
    import json
    if isinstance(output, str):
        output = json.loads(output)
    kinds = ('decisions', 'disagreements', 'unresolved', 'actions')
    if type(output) is not dict or set(output) != set(kinds) or type(snapshot) is not dict or type(snapshot.get('segments')) is not list:
        raise ValueError('invalid_minutes_output')
    for kind in kinds:
        if type(output[kind]) is not list or len(output[kind]) > 100:
            raise ValueError('invalid_minutes_output')
        for item in output[kind]:
            if (type(item) is not dict or set(item) != {'text', 'segment_indices'} or
                type(item['text']) is not str or not item['text'].strip() or len(item['text']) > 4096 or
                type(item['segment_indices']) is not list or not item['segment_indices'] or
                any(type(i) is not int or i < 0 or i >= len(snapshot['segments']) for i in item['segment_indices']) or
                len(set(item['segment_indices'])) != len(item['segment_indices'])):
                raise ValueError('invalid_minutes_output')
    return deepcopy(output)


class HermesMinutesProvider:
    """Use the configured native Hermes runtime, with an empty toolset."""
    def __init__(self, api_host, *, session_id, gateway_session_key, session_model=None):
        from ui26_rating import HermesRatingAnalysis
        self.runtime = HermesRatingAnalysis.from_api_host(api_host, session_id=session_id,
            gateway_session_key=gateway_session_key, session_model=session_model)

    def __call__(self, snapshot):
        import json
        from run_agent import AIAgent
        from toolsets import get_all_toolsets
        runtime, _ = self.runtime._runtime()
        if type(runtime.get('model')) is not str or not runtime['model'].strip():
            raise RuntimeError('minutes_model_unavailable')
        runtime.update(enabled_toolsets=[], disabled_toolsets=list(get_all_toolsets()),
            skip_memory=True, skip_context_files=True, skip_background_review=True,
            quiet_mode=True, verbose_logging=False, save_trajectories=False,
            max_iterations=1, fallback_model=None, session_id='minutes-'+uuid.uuid4().hex,
            session_db=None, ephemeral_system_prompt=(
                'Return only JSON with exactly decisions, disagreements, unresolved, actions. '
                'Each is an array of objects with text and segment_indices. Indices are zero-based '
                'and must refer to the provided segments. Include a decision or action only when '
                'explicitly supported. Put ambiguity in unresolved; never invent facts.'))
        agent = AIAgent(**runtime)
        try:
            self.runtime._empty(agent)
            result = agent.run_conversation(json.dumps(snapshot, ensure_ascii=False), conversation_history=[])
            self.runtime._empty(agent)
            if type(result) is not dict or result.get('completed') is not True or result.get('failed') or result.get('error'):
                raise RuntimeError('minutes_model_failed')
            return validate_minutes_output(snapshot, result.get('final_response'))
        finally:
            agent.close()


class MeetingAdmission:
    """Trusted explicit meeting operations over the current MimiEnterprise source.

    The integrator calls these methods only from authenticated user operations;
    merely opening or rendering a page must not call them. Ownership and deny
    decisions are journalled in the owner's private authority directory.
    """
    def __init__(self, enterprise):
        import os, stat, sqlite3
        self.owner = enterprise
        path = enterprise.root / 'authority' / 'meeting-admission.sqlite3'
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) & 0o077:
                raise PermissionError('meeting_journal_unsafe')
        finally:
            os.close(fd)
        self.path = path
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS owned (account TEXT, principal TEXT, profile TEXT, transcript TEXT, PRIMARY KEY(account,principal,profile,transcript))')
            db.execute('CREATE TABLE IF NOT EXISTS grants (account TEXT, principal TEXT, profile TEXT, kind TEXT, object TEXT, action TEXT, revoked INTEGER NOT NULL, PRIMARY KEY(account,principal,profile,kind,object,action))')
        self._authority = enterprise._authority
        if self._authority is None:
            raise ValueError('active_enterprise_source_required')
        with enterprise.core.notification_fence.hold():
            self._authority.add_listener(self._record_revocations)
            try:
                self._record_revocations()
            except BaseException:
                self._authority.remove_listener(self._record_revocations)
                raise

    def _record_revocations(self):
        import sqlite3
        state = self._authority.current()
        if state is None:
            return
        with sqlite3.connect(self.path) as db:
            for g in state.grants:
                if (g.revoked and (g.domain,g.principal,g.role) ==
                        (self.owner.account,self.owner.principal,'owner') and
                        g.object_kind in ('enterprise_meetings','transcript','meeting_action')):
                    db.execute('INSERT INTO grants VALUES(?,?,?,?,?,?,1) ON CONFLICT(account,principal,profile,kind,object,action) DO UPDATE SET revoked=1',
                               (*self._scope(),g.object_kind,g.object_id,g.action))

    def close(self):
        self._authority.remove_listener(self._record_revocations)

    @staticmethod
    def _text(value):
        return type(value) is str and bool(value) and value == value.strip() and len(value) <= 256 and '\0' not in value

    def _scope(self):
        return (self.owner.account, self.owner.principal, self.owner.profile)

    def _held(self, auth):
        from contextlib import contextmanager
        owner = self.owner
        @contextmanager
        def hold():
            with owner._lock:
                selector = owner._select(auth)
                facts = owner._identity()
                native = owner._native
                if native is None or native['selector'] != selector or owner._authority is not self._authority:
                    raise PermissionError('meeting_source_changed')
                with owner.bindings.session_context(selector) as context:
                    if context is None:
                        raise PermissionError('meeting_source_unavailable')
                    source, binding = context
                    if (binding.customer, binding.principal, binding.session, binding.generation) != (owner.account, owner.principal, native['chat'], native['generation']):
                        raise PermissionError('meeting_source_changed')
                    with owner.ownership.hold(facts, native['chat'], native['generation']):
                        if owner._identity() != facts or source.current() is None:
                            raise PermissionError('meeting_identity_changed')
                        yield source, binding
        return hold()

    def _synchronize(self, db):
        """Reapply only this journal's grants; preserve all unrelated grants."""
        from datetime import datetime, timedelta, timezone
        from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
        from dataclasses import replace
        owner = self.owner
        snapshot = owner._authority.current()
        if snapshot is None or not snapshot.active or snapshot.principal != owner.principal:
            raise PermissionError('meeting_authority_revoked')
        rows = db.execute('SELECT kind,object,action,revoked FROM grants WHERE account=? AND principal=? AND profile=?', self._scope()).fetchall()
        grants = list(snapshot.grants)
        expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
        for kind, obj, action, revoked in rows:
            matches = [i for i,g in enumerate(grants) if (g.domain,g.principal,g.role,g.object_kind,g.object_id,g.action) == (owner.account,owner.principal,'owner',kind,obj,action)]
            # Never turn an existing explicit denial into an allow.
            if any(grants[i].revoked for i in matches):
                revoked = 1
                db.execute('UPDATE grants SET revoked=1 WHERE account=? AND principal=? AND profile=? AND kind=? AND object=? AND action=?', (*self._scope(),kind,obj,action))
            if matches:
                for i in matches:
                    grants[i] = replace(grants[i], revoked=bool(revoked), expires_at=expiry if not revoked else grants[i].expires_at)
            else:
                grants.append(Grant(owner.account,owner.principal,'owner',kind,obj,action,expiry,bool(revoked)))
        db.commit()  # Durable deny before updating volatile authority.
        owner._authority.replace(AuthoritySnapshot(snapshot.principal, True, tuple(grants)))
        return {(kind, obj, action) for kind, obj, action, revoked in db.execute(
            'SELECT kind,object,action,revoked FROM grants WHERE account=? AND principal=? AND profile=?', self._scope()) if revoked}

    def _admit(self, auth, transcript_id, operation, *, create=False):
        import sqlite3
        if not self._text(transcript_id) or operation not in ('save_transcript','load_transcript','get_minutes'):
            raise ValueError('invalid_meeting_operation')
        with self._held(auth):
            with sqlite3.connect(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                owned = db.execute('SELECT 1 FROM owned WHERE account=? AND principal=? AND profile=? AND transcript=?', (*self._scope(),transcript_id)).fetchone()
                if create:
                    with self.owner.core.store._lock:
                        existing = self.owner.core.store.conn.execute('SELECT 1 FROM enterprise_transcript_revisions WHERE domain_id=? AND transcript_id=? LIMIT 1', (self.owner.account,transcript_id)).fetchone()
                    if existing or owned:
                        raise PermissionError('meeting_transcript_exists')
                    db.execute('INSERT INTO owned VALUES(?,?,?,?)', (*self._scope(),transcript_id))
                elif not owned:
                    raise PermissionError('meeting_transcript_not_owned')
                wanted = [('enterprise_meetings', operation, 'execute')]
                wanted += [('transcript', transcript_id, action) for action in (('read','write') if create else (('read','write') if operation == 'get_minutes' else (('write',) if operation == 'save_transcript' else ('read',))))]
                for kind,obj,action in wanted:
                    row=db.execute('SELECT revoked FROM grants WHERE account=? AND principal=? AND profile=? AND kind=? AND object=? AND action=?', (*self._scope(),kind,obj,action)).fetchone()
                    if row and row[0]:
                        raise PermissionError('meeting_grant_revoked')
                    db.execute('INSERT OR IGNORE INTO grants VALUES(?,?,?,?,?,?,0)', (*self._scope(),kind,obj,action))
                denied = self._synchronize(db)
                if any(item in denied for item in wanted):
                    raise PermissionError('meeting_grant_revoked')
        return {'transcript_id':transcript_id, 'operation':operation}

    def create(self, auth, transcript_id):
        return self._admit(auth, transcript_id, 'save_transcript', create=True)

    def admit(self, auth, transcript_id, operation):
        return self._admit(auth, transcript_id, operation)

    def renew(self, auth):
        import sqlite3
        with self._held(auth):
            with sqlite3.connect(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                self._synchronize(db)

    def revoke(self, auth, kind, obj, action):
        import sqlite3
        if kind not in ('enterprise_meetings','transcript','meeting_action') or not self._text(obj) or not self._text(action):
            raise ValueError('invalid_meeting_grant')
        with self._held(auth):
            with sqlite3.connect(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT INTO grants VALUES(?,?,?,?,?,?,1) ON CONFLICT(account,principal,profile,kind,object,action) DO UPDATE SET revoked=1', (*self._scope(),kind,obj,action))
                self._synchronize(db)

    def admit_confirmation(self, auth, minute, assignee, deadline):
        """Grant only the persisted unique reviewed proposal and its receipts."""
        import sqlite3
        from datetime import datetime, timezone
        from assisthub_core.enterprise_auth.policy import Policy
        from assisthub_core.enterprise_meetings.actions import minutes_resolver
        from deploy.mimi_cli.enterprise_binding import CurrentPolicyProjection
        if type(minute) is not dict or type(minute.get('sources')) is not list or not minute['sources'] or type(minute['sources'][0]) is not dict:
            raise ValueError('invalid_meeting_action')
        transcript = minute['sources'][0].get('transcript_id')
        if not self._text(transcript):
            raise ValueError('invalid_meeting_action')
        with self._held(auth) as (source,binding):
            check = CurrentPolicyProjection(source,binding,Policy,lambda: datetime.now(timezone.utc))
            if not check('transcript',transcript,'read'):
                raise PermissionError('meeting_transcript_denied')
            with sqlite3.connect(self.path) as db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute('SELECT 1 FROM owned WHERE account=? AND principal=? AND profile=? AND transcript=?', (*self._scope(),transcript)).fetchone():
                    raise PermissionError('meeting_transcript_not_owned')
                service = self.owner.app.services['enterprise']
                resolver = minutes_resolver(lambda conn, identity: service._minutes_service(conn, identity.customer, check), lambda identity: identity.customer)
                with self.owner.core.store._lock:
                    resolved = resolver(self.owner.core.store.conn, binding, minute, assignee, deadline)
                proposal = resolved['proposal']
                wanted = [('meeting_action',proposal,'read'), ('meeting_action',proposal,'write')] + [('enterprise_meetings',op,'execute') for op in ('confirm_action','receipt','receipt_by_key')]
                for kind,obj,action in wanted:
                    row=db.execute('SELECT revoked FROM grants WHERE account=? AND principal=? AND profile=? AND kind=? AND object=? AND action=?', (*self._scope(),kind,obj,action)).fetchone()
                    if row and row[0]:
                        raise PermissionError('meeting_grant_revoked')
                    db.execute('INSERT OR IGNORE INTO grants VALUES(?,?,?,?,?,?,0)', (*self._scope(),kind,obj,action))
                denied = self._synchronize(db)
                if any(item in denied for item in wanted):
                    raise PermissionError('meeting_grant_revoked')
        return {'proposal':proposal}


# ----------------------------------------------------------------------
# COL01-COL04: Workshop Cross-Group Discussion & Multi-Window Async Handoff
# ----------------------------------------------------------------------


class WorkshopCollaborationError(ValueError):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details or {}


def _require_collab_identity(identity):
    if not isinstance(identity, dict) or identity.get('authenticated') is not True:
        raise WorkshopCollaborationError(401, 'AUTH_REQUIRED', 'Authenticated host identity required')
    principal = identity.get('principal')
    profile = identity.get('profile')
    if not isinstance(principal, str) or not principal.strip() or not isinstance(profile, str) or not profile.strip():
        raise WorkshopCollaborationError(401, 'AUTH_REQUIRED', 'Principal and profile are required')
    return principal.strip(), profile.strip()


def _parse_mentions(text, explicit_mentions=()):
    found = []
    seen = set()
    for m in explicit_mentions or ():
        if isinstance(m, str) and m.strip():
            tok = m.strip().lstrip('@')
            if tok and tok not in seen:
                seen.add(tok)
                found.append(tok)
    if isinstance(text, str):
        for match in re.finditer(r'(?<!\S)@([A-Za-z0-9._:/-]+)', text):
            tok = match.group(1)
            if tok and tok not in seen:
                seen.add(tok)
                found.append(tok)
    return found


import hashlib as _hashlib
import hmac as _hmac
import json as _json
import os as _os
import re as _re
import sqlite3 as _sqlite3
import time as _time
from contextlib import closing as _closing
from copy import deepcopy as _deepcopy
from pathlib import Path as _Path

re = _re


class WorkshopCollaborationHub:
    """Durable cross-group discussion, multi-window routing, and MGRS-enforced async handoff."""

    def __init__(
        self,
        *,
        journal_path=None,
        runtime=None,
        scope=None,
        model_speaker_selector=None,
        allow_everyone=False,
        default_hop_budget=6,
        max_loop_repeats=2,
        clock=None,
    ):
        self.runtime = runtime
        self.scope = tuple(scope) if scope else None
        self.model_speaker_selector = model_speaker_selector
        self.allow_everyone = bool(allow_everyone)
        self.default_hop_budget = int(default_hop_budget)
        self.max_loop_repeats = int(max_loop_repeats)
        self._now = clock if callable(clock) else _time.time
        self._lock = threading.RLock()
        self._mem_conn = None
        if journal_path is None or str(journal_path) == ':memory:':
            self.journal_path = ':memory:'
            self._mem_conn = _sqlite3.connect(':memory:', check_same_thread=False)
            with self._mem_conn:
                self._init_schema(self._mem_conn)
        else:
            path = _Path(journal_path).expanduser()
            if path.is_symlink():
                raise ValueError('collab_journal_symlink_forbidden')
            fd = _os.open(path, _os.O_CREAT | _os.O_APPEND | _os.O_WRONLY | getattr(_os, 'O_NOFOLLOW', 0), 0o600)
            _os.close(fd)
            if path.stat().st_uid != _os.getuid() or path.stat().st_mode & 0o077:
                raise ValueError('private_owned_collab_journal_required')
            self.journal_path = path
            with _closing(_sqlite3.connect(self.journal_path, timeout=10)) as db, db:
                self._init_schema(db)

    @staticmethod
    def _init_schema(db):
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_groups '
            '(group_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, principal TEXT NOT NULL, profile TEXT NOT NULL, data TEXT NOT NULL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_windows '
            '(window_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, group_id TEXT, seat_id TEXT, principal TEXT NOT NULL, profile TEXT NOT NULL, data TEXT NOT NULL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_messages '
            '(seq INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT UNIQUE NOT NULL, group_id TEXT, session_id TEXT NOT NULL, window_id TEXT, principal TEXT NOT NULL, profile TEXT NOT NULL, data TEXT NOT NULL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_handoffs '
            '(delivery_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL, message_id TEXT NOT NULL, '
            'source_session_id TEXT NOT NULL, target_session_id TEXT NOT NULL, task_id TEXT, revision INTEGER NOT NULL, stage TEXT NOT NULL, data TEXT NOT NULL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_outbox '
            '(idempotency_key TEXT PRIMARY KEY, request_hash TEXT NOT NULL, status TEXT NOT NULL, response_json TEXT)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_grants '
            '(grant_id TEXT PRIMARY KEY, principal TEXT NOT NULL, profile TEXT NOT NULL, data TEXT NOT NULL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_revisions '
            '(rev_key TEXT PRIMARY KEY, revision INTEGER NOT NULL, data TEXT NOT NULL)'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_unread '
            '(window_id TEXT NOT NULL, session_id TEXT NOT NULL, unread_count INTEGER NOT NULL DEFAULT 0, last_read_seq INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(window_id, session_id))'
        )
        db.execute(
            'CREATE TABLE IF NOT EXISTS collab_events '
            '(seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, '
            'principal TEXT, profile TEXT, group_id TEXT, session_id TEXT, window_id TEXT, task_id TEXT, delivery_id TEXT, data TEXT NOT NULL)'
        )

    def _connect(self):
        if self._mem_conn is not None:
            return self._mem_conn
        return _sqlite3.connect(self.journal_path, timeout=10)

    def _with_db(self, fn):
        with self._lock:
            if self._mem_conn is not None:
                with self._mem_conn:
                    return fn(self._mem_conn)
            with _closing(_sqlite3.connect(self.journal_path, timeout=10)) as db, db:
                return fn(db)

    @staticmethod
    def _canonical(value):
        return _json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)

    @classmethod
    def _stable(cls, *parts):
        return _hashlib.sha256(cls._canonical(parts).encode('utf-8')).hexdigest()

    def _emit_event(self, db, *, event_id, kind, principal, profile, group_id=None, session_id=None, window_id=None, task_id=None, delivery_id=None, payload=None):
        existing = db.execute('SELECT seq, data FROM collab_events WHERE event_id=?', (event_id,)).fetchone()
        if existing is not None:
            rec = _json.loads(existing[1])
            rec['seq'] = existing[0]
            return rec
        record = {
            'event_id': event_id,
            'kind': kind,
            'scope': {'principal': principal, 'profile': profile},
            'group_id': group_id,
            'session_id': session_id,
            'window_id': window_id,
            'task_id': task_id,
            'delivery_id': delivery_id,
            'occurred_at': self._now(),
            **(payload or {}),
        }
        cur = db.execute(
            'INSERT INTO collab_events (event_id, kind, principal, profile, group_id, session_id, window_id, task_id, delivery_id, data) '
            'VALUES (?,?,?,?,?,?,?,?,?,?)',
            (event_id, kind, principal, profile, group_id, session_id, window_id, task_id, delivery_id, self._canonical(record)),
        )
        record['seq'] = cur.lastrowid
        return record

    def _check_scope(self, identity):
        principal, profile = _require_collab_identity(identity)
        if self.scope is not None and (principal, profile) != self.scope:
            raise WorkshopCollaborationError(403, 'WORKSHOP_FORBIDDEN', 'Scope is not authorized')
        return principal, profile

    _UNSET = object()

    def register_group(
        self,
        identity,
        *,
        group_id,
        session_id,
        name=None,
        members=(),
        muted=None,
        dnd=None,
        stop_forwarding=None,
        reply_in_group_only=None,
        allow_everyone=None,
        hop_budget=None,
    ):
        principal, profile = self._check_scope(identity)
        if not isinstance(group_id, str) or not group_id.strip() or not isinstance(session_id, str) or not session_id.strip():
            raise WorkshopCollaborationError(400, 'INVALID_INPUT', 'group_id and session_id are required')
        base_record = {
            'group_id': group_id.strip(),
            'session_id': session_id.strip(),
            'name': (name or group_id).strip(),
            'members': sorted(set(str(m) for m in members if isinstance(m, str) and m.strip())),
            'muted': False if muted is None else bool(muted),
            'dnd': False if dnd is None else bool(dnd),
            'stop_forwarding': False if stop_forwarding is None else bool(stop_forwarding),
            'reply_in_group_only': False if reply_in_group_only is None else bool(reply_in_group_only),
            'allow_everyone': self.allow_everyone if allow_everyone is None else bool(allow_everyone),
            'hop_budget': self.default_hop_budget if hop_budget is None else int(hop_budget),
            'revision': 1,
            'principal': principal,
            'profile': profile,
        }
        def apply(db):
            record = dict(base_record)
            old = db.execute('SELECT data FROM collab_groups WHERE group_id=?', (record['group_id'],)).fetchone()
            if old:
                prev = _json.loads(old[0])
                if (prev['principal'], prev['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'GROUP_FORBIDDEN', 'Group belongs to another principal or profile')
                record['revision'] = prev.get('revision', 1)
                if muted is None: record['muted'] = bool(prev.get('muted', False))
                if dnd is None: record['dnd'] = bool(prev.get('dnd', False))
                if stop_forwarding is None: record['stop_forwarding'] = bool(prev.get('stop_forwarding', False))
                if reply_in_group_only is None: record['reply_in_group_only'] = bool(prev.get('reply_in_group_only', False))
                if allow_everyone is None and 'allow_everyone' in prev: record['allow_everyone'] = bool(prev['allow_everyone'])
                if hop_budget is None and 'hop_budget' in prev: record['hop_budget'] = int(prev['hop_budget'])
            db.execute(
                'INSERT INTO collab_groups VALUES (?,?,?,?,?) ON CONFLICT(group_id) DO UPDATE SET session_id=excluded.session_id, data=excluded.data',
                (record['group_id'], record['session_id'], principal, profile, self._canonical(record)),
            )
            return _deepcopy(record)
        return self._with_db(apply)

    def register_window(
        self,
        identity,
        *,
        window_id,
        session_id,
        group_id=None,
        seat_id=None,
        private=None,
        muted=None,
        dnd=None,
        stop_forwarding=None,
        active_turn_id=_UNSET,
        steer_supported=None,
    ):
        principal, profile = self._check_scope(identity)
        if not isinstance(window_id, str) or not window_id.strip() or not isinstance(session_id, str) or not session_id.strip():
            raise WorkshopCollaborationError(400, 'INVALID_INPUT', 'window_id and session_id are required')
        base_record = {
            'window_id': window_id.strip(),
            'session_id': session_id.strip(),
            'group_id': group_id.strip() if isinstance(group_id, str) and group_id.strip() else None,
            'seat_id': seat_id.strip() if isinstance(seat_id, str) and seat_id.strip() else None,
            'private': False if private is None else bool(private),
            'muted': False if muted is None else bool(muted),
            'dnd': False if dnd is None else bool(dnd),
            'stop_forwarding': False if stop_forwarding is None else bool(stop_forwarding),
            'active_turn_id': None if active_turn_id is self._UNSET else active_turn_id,
            'steer_supported': False if steer_supported is None else bool(steer_supported),
            'principal': principal,
            'profile': profile,
        }
        def apply(db):
            record = dict(base_record)
            old = db.execute('SELECT data FROM collab_windows WHERE window_id=?', (record['window_id'],)).fetchone()
            if old:
                prev = _json.loads(old[0])
                if (prev['principal'], prev['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'WINDOW_FORBIDDEN', 'Window belongs to another principal or profile')
                if private is None: record['private'] = bool(prev.get('private', False))
                if muted is None: record['muted'] = bool(prev.get('muted', False))
                if dnd is None: record['dnd'] = bool(prev.get('dnd', False))
                if stop_forwarding is None: record['stop_forwarding'] = bool(prev.get('stop_forwarding', False))
                if active_turn_id is self._UNSET: record['active_turn_id'] = prev.get('active_turn_id')
                if steer_supported is None: record['steer_supported'] = bool(prev.get('steer_supported', False))
            db.execute(
                'INSERT INTO collab_windows VALUES (?,?,?,?,?,?,?) ON CONFLICT(window_id) DO UPDATE SET session_id=excluded.session_id, group_id=excluded.group_id, seat_id=excluded.seat_id, data=excluded.data',
                (record['window_id'], record['session_id'], record['group_id'], record['seat_id'], principal, profile, self._canonical(record)),
            )
            db.execute(
                'INSERT OR IGNORE INTO collab_unread (window_id, session_id, unread_count, last_read_seq) VALUES (?,?,0,0)',
                (record['window_id'], record['session_id']),
            )
            return _deepcopy(record)
        return self._with_db(apply)

    def set_flags(
        self,
        identity,
        *,
        group_id=None,
        window_id=None,
        muted=None,
        dnd=None,
        stop_forwarding=None,
        reply_in_group_only=None,
        hop_budget=None,
        active_turn_id=_UNSET if False else None,
        steer_supported=None,
        clear_active_turn=False,
    ):
        principal, profile = self._check_scope(identity)
        if not group_id and not window_id:
            raise WorkshopCollaborationError(400, 'INVALID_INPUT', 'group_id or window_id is required')
        def apply(db):
            updated = {}
            if group_id:
                row = db.execute('SELECT data FROM collab_groups WHERE group_id=?', (group_id,)).fetchone()
                if not row:
                    raise WorkshopCollaborationError(404, 'GROUP_NOT_FOUND', 'Group not found')
                grp = _json.loads(row[0])
                if (grp['principal'], grp['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'GROUP_FORBIDDEN', 'Group belongs to another profile or principal')
                if muted is not None: grp['muted'] = bool(muted)
                if dnd is not None: grp['dnd'] = bool(dnd)
                if stop_forwarding is not None: grp['stop_forwarding'] = bool(stop_forwarding)
                if reply_in_group_only is not None: grp['reply_in_group_only'] = bool(reply_in_group_only)
                if hop_budget is not None: grp['hop_budget'] = int(hop_budget)
                db.execute('UPDATE collab_groups SET data=? WHERE group_id=?', (self._canonical(grp), group_id))
                updated['group'] = grp
            if window_id:
                row = db.execute('SELECT data FROM collab_windows WHERE window_id=?', (window_id,)).fetchone()
                if not row:
                    raise WorkshopCollaborationError(404, 'WINDOW_NOT_FOUND', 'Window not found')
                win = _json.loads(row[0])
                if (win['principal'], win['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'WINDOW_FORBIDDEN', 'Window belongs to another profile or principal')
                if muted is not None: win['muted'] = bool(muted)
                if dnd is not None: win['dnd'] = bool(dnd)
                if stop_forwarding is not None: win['stop_forwarding'] = bool(stop_forwarding)
                if clear_active_turn: win['active_turn_id'] = None
                elif active_turn_id is not None: win['active_turn_id'] = active_turn_id
                if steer_supported is not None: win['steer_supported'] = bool(steer_supported)
                db.execute('UPDATE collab_windows SET data=? WHERE window_id=?', (self._canonical(win), window_id))
                updated['window'] = win
            return updated
        return self._with_db(apply)

    def register_grant(self, identity, *, grant_id, allowed_groups=None, allowed_sessions=None, allowed_artifacts=None, min_revision=1):
        principal, profile = self._check_scope(identity)
        grant = {
            'grant_id': grant_id,
            'scope_ref': f'{principal}:{profile}',
            'principal_ref': principal,
            'profile': profile,
            'allowed_groups': sorted(set(allowed_groups)) if allowed_groups is not None else None,
            'allowed_sessions': sorted(set(allowed_sessions)) if allowed_sessions is not None else None,
            'allowed_artifacts': sorted(set(allowed_artifacts)) if allowed_artifacts is not None else None,
            'min_revision': int(min_revision),
            'revoked': False,
            'grant_version': 1,
        }
        def apply(db):
            db.execute(
                'INSERT INTO collab_grants VALUES (?,?,?,?) ON CONFLICT(grant_id) DO UPDATE SET data=excluded.data',
                (grant_id, principal, profile, self._canonical(grant)),
            )
            return _deepcopy(grant)
        saved = self._with_db(apply)
        if self.runtime is not None and hasattr(self.runtime, 'register_collab_grant'):
            ctx = {
                'principal_ref': principal,
                'scope_ref': f'{principal}:{profile}',
                'origin_event_id': f'collab-grant:{grant_id}',
                'writer_epoch': self.runtime.writer_epoch,
            }
            self.runtime.register_collab_grant(
                ctx,
                f'collab-grant:{grant_id}:{saved["grant_version"]}',
                grant_id=grant_id,
                profile=profile,
                allowed_groups=allowed_groups,
                allowed_sessions=allowed_sessions,
                allowed_artifacts=allowed_artifacts,
                min_revision=min_revision,
            )
        return saved

    def revoke_grant(self, identity, *, grant_id, reason='revoked'):
        principal, profile = self._check_scope(identity)
        def apply(db):
            row = db.execute('SELECT data FROM collab_grants WHERE grant_id=?', (grant_id,)).fetchone()
            if not row:
                raise WorkshopCollaborationError(404, 'GRANT_MISSING', 'Grant not found')
            grant = _json.loads(row[0])
            if (grant['principal_ref'], grant['profile']) != (principal, profile):
                raise WorkshopCollaborationError(403, 'GRANT_FORBIDDEN', 'Grant belongs to another principal or profile')
            grant['revoked'] = True
            grant['revoke_reason'] = reason
            grant['grant_version'] = int(grant.get('grant_version', 1)) + 1
            db.execute('UPDATE collab_grants SET data=? WHERE grant_id=?', (self._canonical(grant), grant_id))
            invalidated = []
            for d_id, raw in db.execute('SELECT delivery_id, data FROM collab_handoffs').fetchall():
                rec = _json.loads(raw)
                env = rec['envelope']
                gref = env.get('grant_ref')
                gid = gref.get('grant_id') if isinstance(gref, dict) else gref
                if gid == grant_id and not rec.get('invalidated'):
                    rec['invalidated'] = True
                    rec['invalidated_reason'] = 'GRANT_REVOKED'
                    rec['invalidated_detail'] = reason
                    db.execute('UPDATE collab_handoffs SET data=? WHERE delivery_id=?', (self._canonical(rec), d_id))
                    self._emit_event(
                        db,
                        event_id=self._stable('grant_revoked', d_id, grant['grant_version']),
                        kind='grant_revoked',
                        principal=principal,
                        profile=profile,
                        group_id=env.get('target_group_id') or env.get('source_group_id'),
                        session_id=env.get('target_session_id'),
                        window_id=env.get('target_window_id'),
                        task_id=env.get('task_id'),
                        delivery_id=d_id,
                        payload={'grant_id': grant_id, 'reason': reason, 'revision': env['revision']},
                    )
                    invalidated.append(d_id)
            return {'grant_id': grant_id, 'revoked': True, 'invalidated_delivery_ids': invalidated}
        res = self._with_db(apply)
        if self.runtime is not None and hasattr(self.runtime, 'revoke_collab_grant'):
            ctx = {
                'principal_ref': principal,
                'scope_ref': f'{principal}:{profile}',
                'origin_event_id': f'collab-revoke:{grant_id}',
                'writer_epoch': self.runtime.writer_epoch,
            }
            self.runtime.revoke_collab_grant(ctx, f'collab-revoke:{grant_id}:{reason}', grant_id=grant_id, reason=reason)
        return res

    def revise_requirement(self, identity, *, source_session_id, new_revision, task_id=None, source_group_id=None, reason='requirement_updated'):
        principal, profile = self._check_scope(identity)
        if type(new_revision) is not int or new_revision < 1:
            raise WorkshopCollaborationError(400, 'REVISION_INVALID', 'Positive integer revision required')
        def apply(db):
            rev_data = {
                'source_session_id': source_session_id,
                'source_group_id': source_group_id,
                'task_id': task_id,
                'revision': new_revision,
                'reason': reason,
                'principal': principal,
                'profile': profile,
                'updated_at': self._now(),
            }
            db.execute(
                'INSERT INTO collab_revisions VALUES (?,?,?) ON CONFLICT(rev_key) DO UPDATE SET revision=excluded.revision, data=excluded.data',
                ('session:' + source_session_id, new_revision, self._canonical(rev_data)),
            )
            if task_id:
                db.execute(
                    'INSERT INTO collab_revisions VALUES (?,?,?) ON CONFLICT(rev_key) DO UPDATE SET revision=excluded.revision, data=excluded.data',
                    ('task:' + task_id, new_revision, self._canonical(rev_data)),
                )
            if source_group_id:
                row = db.execute('SELECT data FROM collab_groups WHERE group_id=?', (source_group_id,)).fetchone()
                if row:
                    grp = _json.loads(row[0])
                    if (grp['principal'], grp['profile']) == (principal, profile):
                        grp['revision'] = max(grp.get('revision', 1), new_revision)
                        db.execute('UPDATE collab_groups SET data=? WHERE group_id=?', (self._canonical(grp), source_group_id))
            invalidated = []
            for d_id, raw in db.execute('SELECT delivery_id, data FROM collab_handoffs').fetchall():
                rec = _json.loads(raw)
                env = rec['envelope']
                if (env.get('principal_ref'), env.get('profile')) not in ((principal, profile), (None, profile), (None, None)):
                    continue
                matches_source = (
                    env.get('source_session_id') == source_session_id
                    or (task_id is not None and env.get('task_id') == task_id)
                    or any(
                        isinstance(c, dict) and (c.get('session_id') == source_session_id or (task_id and c.get('task_id') == task_id))
                        for c in env.get('causality_chain', ())
                    )
                )
                if matches_source and env.get('revision', 1) < new_revision and not rec.get('invalidated'):
                    rec['invalidated'] = True
                    rec['invalidated_reason'] = 'STALE_REVISION'
                    rec['invalidated_detail'] = reason
                    rec['current_revision'] = new_revision
                    db.execute('UPDATE collab_handoffs SET data=? WHERE delivery_id=?', (self._canonical(rec), d_id))
                    self._emit_event(
                        db,
                        event_id=self._stable('rev_invalidated', d_id, new_revision),
                        kind='revision_invalidated',
                        principal=principal,
                        profile=profile,
                        group_id=env.get('target_group_id') or env.get('source_group_id'),
                        session_id=env.get('target_session_id'),
                        window_id=env.get('target_window_id'),
                        task_id=env.get('task_id'),
                        delivery_id=d_id,
                        payload={'source_session_id': source_session_id, 'revision': env['revision'], 'new_revision': new_revision, 'reason': reason},
                    )
                    invalidated.append(d_id)
            return {'source_session_id': source_session_id, 'new_revision': new_revision, 'invalidated_delivery_ids': invalidated}
        res = self._with_db(apply)
        if self.runtime is not None and hasattr(self.runtime, 'propagate_requirement_revision'):
            ctx = {
                'principal_ref': principal,
                'scope_ref': f'{principal}:{profile}',
                'origin_event_id': f'collab-revise:{source_session_id}:{new_revision}',
                'writer_epoch': self.runtime.writer_epoch,
            }
            self.runtime.propagate_requirement_revision(
                ctx,
                f'collab-revise:{source_session_id}:{new_revision}',
                source_session_id=source_session_id,
                new_revision=new_revision,
                task_id=task_id,
                source_group_id=source_group_id,
                reason=reason,
            )
        return res

    def _detect_loop(self, causality_chain, sender, target, topic_key):
        signature_count = 0
        for item in causality_chain or ():
            if isinstance(item, dict):
                if item.get('sender') == sender and item.get('target') == target and item.get('topic') == topic_key:
                    signature_count += 1
        return signature_count >= self.max_loop_repeats

    def select_speakers(
        self,
        group,
        text,
        *,
        mentions=(),
        reply_to=None,
        reply_to_seat=None,
        sender_seat=None,
        causality_chain=(),
        allow_everyone=None,
        model_selector=None,
        all_groups=(),
    ):
        """COL01 speaker selection with @mention, @group, reply-to, cautious @everyone, hop budget & loop breaker."""
        hop_budget = int(group.get('hop_budget', self.default_hop_budget))
        if len(causality_chain or ()) >= hop_budget:
            return {'speakers': [], 'target_groups': [], 'mode': 'stopped', 'loop_broken': True, 'stop_reason': 'HOP_BUDGET_EXCEEDED'}
        if group.get('stop_forwarding'):
            return {'speakers': [], 'target_groups': [], 'mode': 'stopped', 'loop_broken': False, 'stop_reason': 'STOP_FORWARDING'}

        members = list(group.get('members') or ())
        parsed = _parse_mentions(text, mentions)
        can_everyone = group.get('allow_everyone', self.allow_everyone) if allow_everyone is None else bool(allow_everyone)
        selector = model_selector if callable(model_selector) else self.model_speaker_selector
        group_map = {g['group_id']: g for g in (all_groups or ()) if isinstance(g, dict) and g.get('group_id')}

        selected = []
        target_groups = []
        mode = 'autonomous'

        if 'everyone' in parsed:
            if not can_everyone:
                return {'speakers': [], 'target_groups': [], 'mode': 'everyone_denied', 'loop_broken': False, 'stop_reason': 'EVERYONE_FORBIDDEN'}
            mode = 'everyone'
            selected = [m for m in members if m != sender_seat]
        elif parsed:
            mode = 'mention'
            for tok in parsed:
                if tok in members and tok not in selected:
                    selected.append(tok)
                elif tok in group_map and not group.get('reply_in_group_only'):
                    target_g = group_map[tok]
                    if not target_g.get('stop_forwarding') and not target_g.get('dnd'):
                        target_groups.append(tok)
        elif reply_to and reply_to_seat and reply_to_seat in members and reply_to_seat != sender_seat:
            mode = 'reply'
            selected = [reply_to_seat]
        elif callable(selector):
            mode = 'autonomous'
            picked = selector({'group': _deepcopy(group), 'text': text, 'reply_to': reply_to, 'sender_seat': sender_seat, 'members': members})
            if isinstance(picked, (list, tuple)):
                selected = [m for m in picked if m in members and m != sender_seat]

        topic_key = self._stable(text.strip()[:200])
        filtered = []
        loop_broken = False
        for seat in selected:
            if self._detect_loop(causality_chain, sender_seat, seat, topic_key):
                loop_broken = True
                continue
            filtered.append(seat)
        if loop_broken and not filtered and not target_groups:
            return {'speakers': [], 'target_groups': [], 'mode': 'stopped', 'loop_broken': True, 'stop_reason': 'INFINITE_CHATTER_LOOP_BROKEN'}
        return {'speakers': filtered, 'target_groups': target_groups, 'mode': mode, 'loop_broken': loop_broken, 'stop_reason': None}

    def discuss(
        self,
        identity,
        *,
        group_id=None,
        window_id=None,
        session_id=None,
        text,
        sender_seat=None,
        mentions=(),
        reply_to=None,
        attachments=(),
        idempotency_key=None,
        model_selector=None,
        kind='discussion_message',
        takeover_window_id=None,
        causality_chain=(),
        allow_everyone=None,
    ):
        """COL01 natural group/multi-window discussion without forcing heavy engineering tasks or T0 rewrite."""
        principal, profile = self._check_scope(identity)
        if not isinstance(text, str) or not text.strip():
            raise WorkshopCollaborationError(400, 'EMPTY_MESSAGE', 'Nonempty message text required')
        idem = idempotency_key or self._stable('discuss', principal, profile, group_id or '', window_id or '', session_id or '', text, list(mentions), reply_to or '')
        req_hash = self._stable('discuss-req', group_id, window_id, session_id, text, list(mentions), reply_to, kind, takeover_window_id)

        def apply(db):
            prior = db.execute('SELECT request_hash, status, response_json FROM collab_outbox WHERE idempotency_key=?', (idem,)).fetchone()
            if prior is not None:
                if prior[0] != req_hash:
                    raise WorkshopCollaborationError(409, 'IDEMPOTENCY_CONFLICT', 'Idempotency key reused for different message')
                return _json.loads(prior[2])

            group = None
            if group_id:
                row = db.execute('SELECT data FROM collab_groups WHERE group_id=?', (group_id,)).fetchone()
                if not row:
                    raise WorkshopCollaborationError(404, 'GROUP_NOT_FOUND', 'Group not found')
                group = _json.loads(row[0])
                if (group['principal'], group['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'GROUP_FORBIDDEN', 'Group belongs to another profile or principal')

            win = None
            if window_id:
                wrow = db.execute('SELECT data FROM collab_windows WHERE window_id=?', (window_id,)).fetchone()
                if not wrow:
                    raise WorkshopCollaborationError(404, 'WINDOW_NOT_FOUND', 'Window not found')
                win = _json.loads(wrow[0])
                if (win['principal'], win['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'WINDOW_FORBIDDEN', 'Window belongs to another profile or principal')

            eff_session = session_id or (win['session_id'] if win else None) or (group['session_id'] if group else None)
            if not eff_session:
                raise WorkshopCollaborationError(400, 'SESSION_REQUIRED', 'session_id, group_id, or window_id is required')

            msg_id = 'msg-' + self._stable('msg', idem)[:24]

            # Sensitive approvals / logins / payments NEVER broadcast to group chat.
            if kind in ('permission_approval', 'sensitive_login', 'payment_takeover'):
                target_win_id = takeover_window_id or window_id
                if not target_win_id:
                    raise WorkshopCollaborationError(403, 'TAKEOVER_WINDOW_REQUIRED', 'Sensitive action must target a specific authorized takeover window')
                trow = db.execute('SELECT data FROM collab_windows WHERE window_id=?', (target_win_id,)).fetchone()
                if not trow:
                    raise WorkshopCollaborationError(404, 'WINDOW_NOT_FOUND', 'Takeover window not found')
                twin = _json.loads(trow[0])
                if (twin['principal'], twin['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'WINDOW_FORBIDDEN', 'Takeover window belongs to another principal or profile')
                msg_record = {
                    'message_id': msg_id,
                    'kind': kind,
                    'group_id': None,
                    'session_id': twin['session_id'],
                    'window_id': target_win_id,
                    'sender_seat': sender_seat,
                    'text': text,
                    'reply_to': reply_to,
                    'broadcast': False,
                    'takeover_only': True,
                    'requires_formal_task': False,
                }
                cur = db.execute(
                    'INSERT INTO collab_messages (message_id, group_id, session_id, window_id, principal, profile, data) VALUES (?,?,?,?,?,?,?)',
                    (msg_id, None, twin['session_id'], target_win_id, principal, profile, self._canonical(msg_record)),
                )
                msg_record['seq'] = cur.lastrowid
                if not twin.get('muted'):
                    db.execute(
                        'INSERT INTO collab_unread VALUES (?,?,1,0) ON CONFLICT(window_id, session_id) DO UPDATE SET unread_count=unread_count+1',
                        (target_win_id, twin['session_id']),
                    )
                ev = self._emit_event(
                    db,
                    event_id=self._stable('takeover-msg', msg_id),
                    kind='takeover_routed',
                    principal=principal,
                    profile=profile,
                    session_id=twin['session_id'],
                    window_id=target_win_id,
                    payload={'message_id': msg_id, 'kind': kind, 'takeover_only': True},
                )
                resp = {
                    'message': msg_record,
                    'selected_speakers': [],
                    'target_groups': [],
                    'takeover_window_id': target_win_id,
                    'broadcast': False,
                    'requires_formal_task': False,
                    'seq': ev['seq'],
                }
                db.execute('INSERT INTO collab_outbox VALUES (?,?,?,?)', (idem, req_hash, 'DONE', self._canonical(resp)))
                return resp

            reply_seat = None
            if reply_to:
                rrow = db.execute('SELECT data FROM collab_messages WHERE message_id=?', (reply_to,)).fetchone()
                if rrow:
                    reply_seat = _json.loads(rrow[0]).get('sender_seat')

            all_groups = [
                _json.loads(r[0])
                for r in db.execute('SELECT data FROM collab_groups WHERE principal=? AND profile=?', (principal, profile)).fetchall()
            ]
            effective_sender_seat = sender_seat if sender_seat is not None else (win.get('seat_id') if win else None)
            selection = (
                self.select_speakers(
                    group,
                    text,
                    mentions=mentions,
                    reply_to=reply_to,
                    reply_to_seat=reply_seat,
                    sender_seat=effective_sender_seat,
                    causality_chain=causality_chain,
                    allow_everyone=allow_everyone,
                    model_selector=model_selector,
                    all_groups=all_groups,
                )
                if group is not None
                else {'speakers': [], 'target_groups': [], 'mode': 'direct', 'loop_broken': False, 'stop_reason': None}
            )
            msg_record = {
                'message_id': msg_id,
                'kind': kind,
                'group_id': group_id,
                'session_id': eff_session,
                'window_id': window_id,
                'sender_seat': effective_sender_seat,
                'text': text,
                'mentions': _parse_mentions(text, mentions),
                'reply_to': reply_to,
                'attachments': list(attachments),
                'selected_speakers': selection['speakers'],
                'target_groups': selection['target_groups'],
                'speaker_mode': selection['mode'],
                'loop_broken': selection['loop_broken'],
                'stop_reason': selection['stop_reason'],
                'requires_formal_task': False,
                'source_jump': {
                    'source_group_id': group_id,
                    'source_session_id': eff_session,
                    'source_window_id': window_id,
                    'source_message_id': msg_id,
                    'reply_to': reply_to,
                },
            }
            cur = db.execute(
                'INSERT INTO collab_messages (message_id, group_id, session_id, window_id, principal, profile, data) VALUES (?,?,?,?,?,?,?)',
                (msg_id, group_id, eff_session, window_id, principal, profile, self._canonical(msg_record)),
            )
            msg_record['seq'] = cur.lastrowid

            # Update unread counters for participating windows (except sender's own window, and respecting muted/dnd).
            win_rows = db.execute(
                'SELECT window_id, session_id, data FROM collab_windows WHERE principal=? AND profile=?',
                (principal, profile),
            ).fetchall()
            notified_windows = []
            for wid, wsid, wraw in win_rows:
                w = _json.loads(wraw)
                if wid == window_id or w.get('private'):
                    continue
                same_group = group_id is not None and w.get('group_id') == group_id
                is_mentioned_seat = w.get('seat_id') in selection['speakers']
                is_target_group = w.get('group_id') in selection['target_groups']
                if same_group or is_mentioned_seat or is_target_group:
                    if not (w.get('muted') or w.get('dnd') or (group and group.get('muted'))):
                        db.execute(
                            'INSERT INTO collab_unread VALUES (?,?,1,0) ON CONFLICT(window_id, session_id) DO UPDATE SET unread_count=unread_count+1',
                            (wid, wsid),
                        )
                        notified_windows.append(wid)

            ev = self._emit_event(
                db,
                event_id=self._stable('discuss-ev', msg_id),
                kind='discussion_message',
                principal=principal,
                profile=profile,
                group_id=group_id,
                session_id=eff_session,
                window_id=window_id,
                payload={
                    'message_id': msg_id,
                    'selected_speakers': selection['speakers'],
                    'target_groups': selection['target_groups'],
                    'requires_formal_task': False,
                    'loop_broken': selection['loop_broken'],
                    'stop_reason': selection['stop_reason'],
                    'source_jump': msg_record['source_jump'],
                },
            )
            resp = {
                'message': msg_record,
                'selected_speakers': selection['speakers'],
                'target_groups': selection['target_groups'],
                'speaker_mode': selection['mode'],
                'loop_broken': selection['loop_broken'],
                'stop_reason': selection['stop_reason'],
                'notified_windows': notified_windows,
                'requires_formal_task': False,
                'seq': ev['seq'],
            }
            db.execute('INSERT INTO collab_outbox VALUES (?,?,?,?)', (idem, req_hash, 'DONE', self._canonical(resp)))
            return resp

        return self._with_db(apply)

    def send_handoff(
        self,
        identity,
        *,
        source_session_id,
        target_session_id,
        grant_ref,
        message_id=None,
        source_group_id=None,
        target_group_id=None,
        source_window_id=None,
        target_window_id=None,
        source_seat_id=None,
        target_seat_id=None,
        task_id=None,
        attempt_id=None,
        revision=1,
        causality_chain=(),
        hop_budget=None,
        body='',
        summary='',
        reply_to=None,
        mentions=(),
        attachments=(),
        capsule_refs=(),
        idempotency_key=None,
        requires_formal_task=False,
        steer=False,
        kind='handoff_request',
        simulate_unknown_ack=False,
    ):
        """COL02-COL04 durable cross-window / cross-group handoff with MGRS & idempotency."""
        from mimi_orchestration.contracts import ContractError, build_handoff_envelope, verify_handoff_grant

        principal, profile = self._check_scope(identity)
        msg_id = message_id or ('ho-' + self._stable('ho-msg', source_session_id, target_session_id, revision, body, summary, reply_to or '', idempotency_key or '')[:24])
        try:
            env = build_handoff_envelope(
                message_id=msg_id,
                source_session_id=source_session_id,
                target_session_id=target_session_id,
                grant_ref=grant_ref,
                revision=revision,
                source_group_id=source_group_id,
                target_group_id=target_group_id,
                source_window_id=source_window_id,
                target_window_id=target_window_id,
                source_seat_id=source_seat_id,
                target_seat_id=target_seat_id,
                task_id=task_id,
                attempt_id=attempt_id,
                causality_chain=causality_chain,
                hop_budget=self.default_hop_budget if hop_budget is None else hop_budget,
                scope_ref=f'{principal}:{profile}',
                principal_ref=principal,
                profile=profile,
                kind=kind,
                body=body,
                summary=summary,
                reply_to=reply_to,
                mentions=mentions,
                attachments=attachments,
                capsule_refs=capsule_refs,
                idempotency_key=idempotency_key,
                requires_formal_task=requires_formal_task,
                steer=steer,
            )
        except ContractError as exc:
            code = str(exc)
            status = 403 if code in ('CROSS_PROFILE_FORBIDDEN', 'WRONG_GROUP', 'UNAUTHORIZED_ATTACHMENT', 'GRANT_REVOKED') else 409 if code in ('STALE_REVISION', 'HOP_BUDGET_EXCEEDED') else 400
            raise WorkshopCollaborationError(status, code, code) from exc

        idem = env['idempotency_key']
        req_hash = env['envelope_sha256']

        def apply(db):
            prior = db.execute('SELECT request_hash, status, response_json FROM collab_outbox WHERE idempotency_key=?', (idem,)).fetchone()
            if prior is not None:
                if prior[0] != req_hash:
                    raise WorkshopCollaborationError(409, 'IDEMPOTENCY_CONFLICT', 'Idempotency key belongs to different handoff payload')
                return _json.loads(prior[2])

            # Check source/target group flags (stop_forwarding / reply_in_group_only / cross-profile).
            if source_group_id:
                srow = db.execute('SELECT data FROM collab_groups WHERE group_id=?', (source_group_id,)).fetchone()
                if srow:
                    sgrp = _json.loads(srow[0])
                    if (sgrp['principal'], sgrp['profile']) != (principal, profile):
                        raise WorkshopCollaborationError(403, 'CROSS_PROFILE_FORBIDDEN', 'Source group belongs to another profile or principal')
                    if sgrp.get('stop_forwarding'):
                        raise WorkshopCollaborationError(409, 'STOP_FORWARDING', 'Source group has stopped forwarding')
                    if sgrp.get('reply_in_group_only') and target_group_id and target_group_id != source_group_id:
                        raise WorkshopCollaborationError(403, 'REPLY_IN_GROUP_ONLY', 'Source group restricts replies to this group only')
            if target_group_id:
                trow = db.execute('SELECT data FROM collab_groups WHERE group_id=?', (target_group_id,)).fetchone()
                if trow:
                    tgrp = _json.loads(trow[0])
                    if (tgrp['principal'], tgrp['profile']) != (principal, profile):
                        raise WorkshopCollaborationError(403, 'CROSS_PROFILE_FORBIDDEN', 'Target group belongs to another profile or principal')
                    if tgrp.get('stop_forwarding'):
                        raise WorkshopCollaborationError(409, 'STOP_FORWARDING', 'Target group has stopped forwarding')

            # Infinite chatter loop detection on handoffs.
            topic_key = self._stable((body or summary or '').strip()[:200])
            if self._detect_loop(causality_chain, source_session_id, target_session_id, topic_key):
                raise WorkshopCollaborationError(409, 'INFINITE_CHATTER_LOOP_BROKEN', 'Infinite cross-window chatter loop prevented')

            # MGRS G05/G07 grant + revision check.
            gid = grant_ref.get('grant_id') if isinstance(grant_ref, dict) else grant_ref
            grow = db.execute('SELECT data FROM collab_grants WHERE grant_id=?', (gid,)).fetchone()
            if not grow:
                raise WorkshopCollaborationError(403, 'GRANT_MISSING', 'Handoff grant is not registered')
            grant = _json.loads(grow[0])
            cur_rev = None
            rrow = db.execute('SELECT revision FROM collab_revisions WHERE rev_key=?', ('session:' + source_session_id,)).fetchone()
            if rrow:
                cur_rev = rrow[0]
            if task_id:
                t_rrow = db.execute('SELECT revision FROM collab_revisions WHERE rev_key=?', ('task:' + task_id,)).fetchone()
                if t_rrow:
                    cur_rev = max(cur_rev or 0, t_rrow[0])
            try:
                verify_handoff_grant(
                    env,
                    grant,
                    target_group_id=target_group_id,
                    target_profile=profile,
                    target_session_id=target_session_id,
                    current_revision=cur_rev,
                )
            except ContractError as exc:
                code = str(exc)
                status = 409 if code == 'STALE_REVISION' else 403
                raise WorkshopCollaborationError(status, code, code) from exc

            # Check target window busy / steer vs queue boundary & DND/mute.
            twin = None
            if target_window_id:
                wrow = db.execute('SELECT data FROM collab_windows WHERE window_id=?', (target_window_id,)).fetchone()
                if wrow:
                    twin = _json.loads(wrow[0])
                    if (twin['principal'], twin['profile']) != (principal, profile):
                        raise WorkshopCollaborationError(403, 'CROSS_PROFILE_FORBIDDEN', 'Target window belongs to another profile or principal')
            if twin is None:
                wrow = db.execute(
                    'SELECT data FROM collab_windows WHERE session_id=? AND principal=? AND profile=? LIMIT 1',
                    (target_session_id, principal, profile),
                ).fetchone()
                if wrow:
                    twin = _json.loads(wrow[0])

            delivery_state = 'ROUTED_TO_INBOX'
            if twin is not None:
                if twin.get('stop_forwarding'):
                    raise WorkshopCollaborationError(409, 'STOP_FORWARDING', 'Target window has stopped forwarding')
                if twin.get('active_turn_id'):
                    if steer and twin.get('steer_supported'):
                        delivery_state = 'STEERED_ACTIVE_TURN'
                    else:
                        delivery_state = 'QUEUED_FOR_ACTIVE_TURN'

            source_jump = {
                'source_group_id': source_group_id,
                'source_session_id': source_session_id,
                'source_window_id': source_window_id,
                'source_message_id': msg_id,
                'reply_to': reply_to,
                'causality_chain': list(causality_chain),
                'artifact_refs': [a['ref'] for a in env['attachments']],
                'capsule_refs': [c.get('result_ref') for c in env['capsule_refs'] if isinstance(c, dict) and c.get('result_ref')],
            }
            record = {
                'delivery_id': env['delivery_id'],
                'idempotency_key': idem,
                'message_id': msg_id,
                'envelope': env,
                'stage': 'Routed',
                'durable': True,
                'routed': True,
                'consumed': False,
                'accepted': False,
                'invalidated': False,
                'invalidated_reason': None,
                'delivery_state': delivery_state,
                'request_included': False,
                'step_observed': False,
                'request_trace_id': None,
                'acceptance_proof': None,
                'delivery_receipt': {
                    'delivery_id': env['delivery_id'],
                    'idempotency_key': idem,
                    'status': delivery_state,
                    'source_session_id': source_session_id,
                    'target_session_id': target_session_id,
                    'payload_sha256': env['envelope_sha256'],
                },
                'source_jump': source_jump,
                'created_at': self._now(),
                'updated_at': self._now(),
            }
            db.execute(
                'INSERT INTO collab_handoffs VALUES (?,?,?,?,?,?,?,?,?)',
                (
                    record['delivery_id'],
                    idem,
                    msg_id,
                    source_session_id,
                    target_session_id,
                    task_id,
                    revision,
                    record['stage'],
                    self._canonical(record),
                ),
            )
            eff_win_id = target_window_id or (twin['window_id'] if twin else None)
            if eff_win_id and not ((twin and (twin.get('muted') or twin.get('dnd')))):
                db.execute(
                    'INSERT INTO collab_unread VALUES (?,?,1,0) ON CONFLICT(window_id, session_id) DO UPDATE SET unread_count=unread_count+1',
                    (eff_win_id, target_session_id),
                )
            ev = self._emit_event(
                db,
                event_id=self._stable('handoff-routed', env['delivery_id']),
                kind='handoff_routed',
                principal=principal,
                profile=profile,
                group_id=target_group_id or source_group_id,
                session_id=target_session_id,
                window_id=eff_win_id,
                task_id=task_id,
                delivery_id=env['delivery_id'],
                payload={
                    'message_id': msg_id,
                    'revision': revision,
                    'stage': 'Routed',
                    'delivery_state': delivery_state,
                    'delivery_receipt': record['delivery_receipt'],
                    'source_jump': source_jump,
                },
            )
            record['seq'] = ev['seq']
            db.execute('UPDATE collab_handoffs SET data=? WHERE delivery_id=?', (self._canonical(record), record['delivery_id']))
            db.execute('INSERT INTO collab_outbox VALUES (?,?,?,?)', (idem, req_hash, 'DONE', self._canonical(record)))
            return record

        record = self._with_db(apply)
        if self.runtime is not None and hasattr(self.runtime, 'submit_handoff'):
            ctx = {
                'principal_ref': principal,
                'scope_ref': f'{principal}:{profile}',
                'origin_event_id': f'collab-handoff:{record["delivery_id"]}',
                'writer_epoch': self.runtime.writer_epoch,
            }
            # Best-effort mirror when runtime already has matching grant registered.
            if self.runtime.get_collab_grant(grant_ref.get('grant_id') if isinstance(grant_ref, dict) else grant_ref) is not None:
                self.runtime.submit_handoff(ctx, f'collab-handoff:{record["delivery_id"]}', env)
        if simulate_unknown_ack:
            raise WorkshopCollaborationError(503, 'OUTCOME_UNKNOWN', 'Acknowledgement lost; retry with same idempotency_key', {'idempotency_key': idem})
        return record

    def reconcile_handoff(self, identity, *, delivery_id=None, idempotency_key=None):
        principal, profile = self._check_scope(identity)
        def query(db):
            if idempotency_key:
                row = db.execute('SELECT response_json FROM collab_outbox WHERE idempotency_key=?', (idempotency_key,)).fetchone()
                if row and row[0]:
                    rec = _json.loads(row[0])
                    if (rec['envelope'].get('principal_ref'), rec['envelope'].get('profile')) == (principal, profile):
                        return rec
            if delivery_id:
                row = db.execute('SELECT data FROM collab_handoffs WHERE delivery_id=?', (delivery_id,)).fetchone()
                if row:
                    rec = _json.loads(row[0])
                    if (rec['envelope'].get('principal_ref'), rec['envelope'].get('profile')) == (principal, profile):
                        return rec
            return {'status': 'UNKNOWN', 'delivery_id': delivery_id, 'idempotency_key': idempotency_key}
        return self._with_db(query)

    def mark_consumed(
        self,
        identity,
        delivery_id,
        *,
        request_trace_id,
        request_included=True,
        step_observed=True,
        proof=None,
        require_proof=False,
    ):
        from mimi_orchestration.contracts import ContractError, verify_handoff_grant

        principal, profile = self._check_scope(identity)
        if not isinstance(request_trace_id, str) or not request_trace_id.strip():
            raise WorkshopCollaborationError(400, 'INVALID_CONSUMPTION_PROOF', 'Valid request_trace_id is required')

        def apply(db):
            row = db.execute('SELECT data FROM collab_handoffs WHERE delivery_id=?', (delivery_id,)).fetchone()
            if not row:
                raise WorkshopCollaborationError(404, 'HANDOFF_NOT_FOUND', 'Handoff not found')
            rec = _json.loads(row[0])
            if rec.get('invalidated'):
                raise WorkshopCollaborationError(409, rec.get('invalidated_reason') or 'HANDOFF_INVALIDATED', 'Handoff was invalidated')
            env = rec['envelope']
            expected_sha256 = env['envelope_sha256']
            gid = env['grant_ref'].get('grant_id') if isinstance(env['grant_ref'], dict) else env['grant_ref']
            grow = db.execute('SELECT data FROM collab_grants WHERE grant_id=?', (gid,)).fetchone()
            grant = _json.loads(grow[0]) if grow else None
            rrow = db.execute('SELECT revision FROM collab_revisions WHERE rev_key=?', ('session:' + env['source_session_id'],)).fetchone()
            cur_rev = rrow[0] if rrow else None
            try:
                verify_handoff_grant(env, grant, target_profile=profile, current_revision=cur_rev)
            except ContractError as exc:
                raise WorkshopCollaborationError(409 if str(exc) == 'STALE_REVISION' else 403, str(exc), str(exc)) from exc

            if proof is None:
                if require_proof:
                    raise WorkshopCollaborationError(409, 'CONSUMPTION_PROOF_REQUIRED', 'Delivery receipt proof with payload_sha256 is required')
            else:
                if not isinstance(proof, dict):
                    raise WorkshopCollaborationError(400, 'INVALID_CONSUMPTION_PROOF', 'Delivery receipt proof must be a dict')
                if 'delivery_id' in proof and proof['delivery_id'] != delivery_id:
                    raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Proof delivery_id mismatch')
                if 'request_trace_id' in proof and proof['request_trace_id'] != request_trace_id:
                    raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Proof request_trace_id mismatch')
                if 'revision' in proof and proof['revision'] != env['revision']:
                    raise WorkshopCollaborationError(409, 'STALE_REVISION', 'Proof revision mismatch')
                if 'request_included' in proof and proof['request_included'] is not True:
                    raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Proof request_included must be True')
                if step_observed and 'step_observed' in proof and proof['step_observed'] is not True:
                    raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Proof step_observed must be True')
                if require_proof and (proof.get('request_included') is not True or (step_observed and proof.get('step_observed') is not True)):
                    raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Proof must confirm request_included and step_observed')
                proof_sha = proof.get('payload_sha256')
                if not isinstance(proof_sha, str) or not proof_sha or not _hmac.compare_digest(proof_sha, expected_sha256):
                    raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Proof payload_sha256 missing or mismatched')

            if step_observed and not (request_included or (rec.get('request_included') and rec.get('request_trace_id') == request_trace_id)):
                raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Cannot mark step_observed without request_included')

            if request_included:
                rec['request_included'] = True
                rec['request_trace_id'] = request_trace_id
            if step_observed and rec['request_included'] and rec.get('request_trace_id') == request_trace_id:
                rec['step_observed'] = True
                rec['consumed'] = True
                if rec['stage'] in ('Durable', 'Routed'):
                    rec['stage'] = 'Consumed'
            rec['consumption_proof'] = {
                **(proof if isinstance(proof, dict) else {}),
                'delivery_id': delivery_id,
                'request_trace_id': request_trace_id,
                'request_included': bool(rec['request_included']),
                'step_observed': bool(rec['step_observed']),
                'payload_sha256': expected_sha256,
            }
            rec['updated_at'] = self._now()
            ev = self._emit_event(
                db,
                event_id=self._stable('consumed', delivery_id, request_trace_id, bool(rec['step_observed'])),
                kind='handoff_consumed' if rec['consumed'] else 'handoff_request_included',
                principal=principal,
                profile=profile,
                group_id=env.get('target_group_id') or env.get('source_group_id'),
                session_id=env['target_session_id'],
                window_id=env.get('target_window_id'),
                task_id=env.get('task_id'),
                delivery_id=delivery_id,
                payload={
                    'message_id': env['message_id'],
                    'revision': env['revision'],
                    'stage': rec['stage'],
                    'request_included': rec['request_included'],
                    'step_observed': rec['step_observed'],
                    'payload_sha256': expected_sha256,
                },
            )
            rec['seq'] = ev['seq']
            db.execute('UPDATE collab_handoffs SET stage=?, data=? WHERE delivery_id=?', (rec['stage'], self._canonical(rec), delivery_id))
            db.execute('UPDATE collab_outbox SET response_json=? WHERE idempotency_key=?', (self._canonical(rec), rec['idempotency_key']))
            return rec
        return self._with_db(apply)

    def mark_accepted(self, identity, delivery_id, *, result_ref=None, acceptance_proof=None):
        principal, profile = self._check_scope(identity)
        def apply(db):
            row = db.execute('SELECT data FROM collab_handoffs WHERE delivery_id=?', (delivery_id,)).fetchone()
            if not row:
                raise WorkshopCollaborationError(404, 'HANDOFF_NOT_FOUND', 'Handoff not found')
            rec = _json.loads(row[0])
            if rec.get('invalidated'):
                raise WorkshopCollaborationError(409, rec.get('invalidated_reason') or 'HANDOFF_INVALIDATED', 'Handoff was invalidated')
            if not (rec.get('consumed') and rec.get('request_included') and rec.get('step_observed')):
                raise WorkshopCollaborationError(409, 'HANDOFF_NOT_CONSUMED', 'Cannot accept handoff before real request consumption')
            env = rec['envelope']
            expected_sha256 = env['envelope_sha256']
            c_proof = rec.get('consumption_proof')
            if (
                not isinstance(c_proof, dict)
                or c_proof.get('request_included') is not True
                or c_proof.get('step_observed') is not True
                or not isinstance(c_proof.get('payload_sha256'), str)
                or not _hmac.compare_digest(c_proof['payload_sha256'], expected_sha256)
            ):
                raise WorkshopCollaborationError(409, 'INVALID_CONSUMPTION_PROOF', 'Valid consumption_proof with payload_sha256 match is required before acceptance')
            if acceptance_proof is not None:
                if not isinstance(acceptance_proof, dict):
                    raise WorkshopCollaborationError(400, 'INVALID_ACCEPTANCE_PROOF', 'acceptance_proof must be a dict')
                if 'request_included' in acceptance_proof and acceptance_proof['request_included'] is not True:
                    raise WorkshopCollaborationError(409, 'INVALID_ACCEPTANCE_PROOF', 'acceptance_proof request_included must be True')
                if 'step_observed' in acceptance_proof and acceptance_proof['step_observed'] is not True:
                    raise WorkshopCollaborationError(409, 'INVALID_ACCEPTANCE_PROOF', 'acceptance_proof step_observed must be True')
                if 'revision' in acceptance_proof and acceptance_proof['revision'] != env['revision']:
                    raise WorkshopCollaborationError(409, 'STALE_REVISION', 'acceptance_proof revision mismatch')
                acc_sha = acceptance_proof.get('payload_sha256')
                if acc_sha is not None and (not isinstance(acc_sha, str) or not _hmac.compare_digest(acc_sha, expected_sha256)):
                    raise WorkshopCollaborationError(409, 'INVALID_ACCEPTANCE_PROOF', 'acceptance_proof payload_sha256 mismatch')

            rec['accepted'] = True
            rec['stage'] = 'Accepted'
            rec['acceptance_proof'] = {
                **(acceptance_proof if isinstance(acceptance_proof, dict) else {}),
                'result_ref': result_ref,
                'request_trace_id': rec.get('request_trace_id'),
                'revision': env['revision'],
                'payload_sha256': expected_sha256,
            }
            rec['delivery_receipt'] = {
                **rec['delivery_receipt'],
                'status': 'ACCEPTED',
                'result_ref': result_ref,
                'payload_sha256': expected_sha256,
            }
            rec['updated_at'] = self._now()
            ev = self._emit_event(
                db,
                event_id=self._stable('accepted', delivery_id),
                kind='handoff_accepted',
                principal=principal,
                profile=profile,
                group_id=env.get('target_group_id') or env.get('source_group_id'),
                session_id=env['target_session_id'],
                window_id=env.get('target_window_id'),
                task_id=env.get('task_id'),
                delivery_id=delivery_id,
                payload={'message_id': env['message_id'], 'revision': env['revision'], 'stage': 'Accepted', 'acceptance_proof': rec['acceptance_proof']},
            )
            rec['seq'] = ev['seq']
            db.execute('UPDATE collab_handoffs SET stage=?, data=? WHERE delivery_id=?', ('Accepted', self._canonical(rec), delivery_id))
            db.execute('UPDATE collab_outbox SET response_json=? WHERE idempotency_key=?', (self._canonical(rec), rec['idempotency_key']))
            return rec
        return self._with_db(apply)

    def mark_read(self, identity, *, window_id, session_id, up_to_seq=None):
        principal, profile = self._check_scope(identity)
        def apply(db):
            row = db.execute('SELECT data FROM collab_windows WHERE window_id=?', (window_id,)).fetchone()
            if row:
                win = _json.loads(row[0])
                if (win['principal'], win['profile']) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'WINDOW_FORBIDDEN', 'Window belongs to another principal or profile')
            cur_seq = up_to_seq
            if cur_seq is None:
                m = db.execute('SELECT COALESCE(MAX(seq), 0) FROM collab_events').fetchone()
                cur_seq = m[0] if m else 0
            db.execute(
                'INSERT INTO collab_unread VALUES (?,?,0,?) ON CONFLICT(window_id, session_id) DO UPDATE SET unread_count=0, last_read_seq=excluded.last_read_seq',
                (window_id, session_id, int(cur_seq)),
            )
            return {'window_id': window_id, 'session_id': session_id, 'unread_count': 0, 'last_read_seq': int(cur_seq)}
        return self._with_db(apply)

    def inbox(self, identity, *, window_id=None, session_id=None, group_id=None):
        principal, profile = self._check_scope(identity)
        def query(db):
            if window_id:
                wrow = db.execute('SELECT principal, profile FROM collab_windows WHERE window_id=?', (window_id,)).fetchone()
                if wrow and (wrow[0], wrow[1]) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'CROSS_PROFILE_FORBIDDEN', 'Window belongs to another principal or profile')
            if group_id:
                grow = db.execute('SELECT principal, profile FROM collab_groups WHERE group_id=?', (group_id,)).fetchone()
                if grow and (grow[0], grow[1]) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'CROSS_PROFILE_FORBIDDEN', 'Group belongs to another principal or profile')
            if session_id:
                w_owner = db.execute('SELECT principal, profile FROM collab_windows WHERE session_id=? LIMIT 1', (session_id,)).fetchone()
                if w_owner and (w_owner[0], w_owner[1]) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'CROSS_PROFILE_FORBIDDEN', 'Session belongs to another principal or profile')
                g_owner = db.execute('SELECT principal, profile FROM collab_groups WHERE session_id=? LIMIT 1', (session_id,)).fetchone()
                if g_owner and (g_owner[0], g_owner[1]) != (principal, profile):
                    raise WorkshopCollaborationError(403, 'CROSS_PROFILE_FORBIDDEN', 'Session belongs to another principal or profile')
            items = []
            for _, raw in db.execute('SELECT delivery_id, data FROM collab_handoffs ORDER BY rowid').fetchall():
                rec = _json.loads(raw)
                env = rec['envelope']
                if env.get('profile') not in (None, profile) or env.get('principal_ref') not in (None, principal):
                    continue
                if session_id and env.get('target_session_id') != session_id:
                    continue
                if group_id and env.get('target_group_id') != group_id:
                    continue
                if window_id and env.get('target_window_id') not in (None, window_id):
                    continue
                items.append(rec)
            unread = 0
            if window_id and session_id:
                urow = db.execute('SELECT unread_count FROM collab_unread WHERE window_id=? AND session_id=?', (window_id, session_id)).fetchone()
                unread = urow[0] if urow else 0
            elif session_id:
                urow = db.execute('SELECT COALESCE(SUM(unread_count), 0) FROM collab_unread WHERE session_id=?', (session_id,)).fetchone()
                unread = urow[0] if urow else 0
            max_seq = db.execute('SELECT COALESCE(MAX(seq), 0) FROM collab_events').fetchone()[0]
            return {'items': items, 'unread_count': unread, 'cursor_seq': max_seq}
        return self._with_db(query)

    def events(self, identity, *, after_seq=0, limit=100, group_id=None, session_id=None, task_id=None):
        principal, profile = self._check_scope(identity)
        if type(after_seq) is not int or after_seq < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise WorkshopCollaborationError(400, 'INVALID_QUERY', 'Invalid event cursor parameters')
        def query(db):
            rows = db.execute(
                'SELECT seq, data FROM collab_events WHERE seq > ? AND principal=? AND profile=? ORDER BY seq ASC',
                (after_seq, principal, profile),
            ).fetchall()
            out = []
            for seq, raw in rows:
                ev = _json.loads(raw)
                ev['seq'] = seq
                if group_id and ev.get('group_id') != group_id:
                    continue
                if session_id and ev.get('session_id') != session_id:
                    continue
                if task_id and ev.get('task_id') != task_id:
                    continue
                out.append(ev)
                if len(out) >= limit:
                    break
            max_seq = db.execute('SELECT COALESCE(MAX(seq), 0) FROM collab_events WHERE principal=? AND profile=?', (principal, profile)).fetchone()[0]
            return {
                'events': out,
                'after_seq': after_seq,
                'next_seq': out[-1]['seq'] if out else after_seq,
                'cursor_seq': max_seq,
                'has_more': bool(out and out[-1]['seq'] < max_seq),
                'scope': {'principal': principal, 'profile': profile},
            }
        return self._with_db(query)
