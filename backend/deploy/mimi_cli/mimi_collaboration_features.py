"""Owned, on-demand browser host; integration does not mint meeting grants.

The host's authorization callback must verify current owner/session authority on
*every* call. The browser is an ephemeral Playwright context, never a user's
existing browser profile. All effects use the same C-B authority.
"""
import asyncio
import threading
import uuid

from adapters.browser_runtime.engine import BrowserEngine, BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService, BrowserHostError
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from assisthub_core import enterprise_contracts as cb


class OwnedBrowser:
    def __init__(self, authorize, *, executable=None, args=None, timeout=30):
        if not callable(authorize):
            raise ValueError('trusted_authorizer_required')
        self.authorize, self.executable, self.args = authorize, executable, args
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name='mimi-browser', daemon=True)
        self.thread.start()
        ready = threading.Event()
        self.loop.call_soon_threadsafe(ready.set)
        if not ready.wait(timeout):
            raise RuntimeError('browser_loop_unavailable')
        self.service = BrowserHostService(self.loop, authorize, timeout=timeout)
        self._lock = threading.RLock()
        self._scopes = {}
        self._launches = []
        self._closed = False
        self._closing = False
        self.timeout = timeout

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(self.timeout)

    async def _start(self, scope):
        principal, profile, session_id = scope
        if self.authorize(principal=principal, profile=profile, session_id=session_id) is not True:
            raise PermissionError('browser_scope_denied')
        engine = await BrowserEngine.launch(self.executable, self.args)
        try:
            token = lambda: 'opaque:' + uuid.uuid4().hex
            identity = token()
            ref = dict(customer_domain=token(), identity=identity, profile_ref=token(),
                       runtime_instance=token(), generation=1, control_owner=identity)
            authority = AtomicSessionAuthority(ref, engine, cb.validate_cb_operational_request,
                                               cb.validate_cb_result, cb.CB_VERSION)
            bound = BoundBrowserSession(engine, authority, ref, cb.validate_cb_operational_request,
                                        cb.validate_cb_result)
            await self.service.register(principal=principal, profile=profile, session_id=session_id,
                reference=ref, bound=bound, authority=authority, viewport={'width':1366,'height':900},
                close_callback=engine.close)
            return ref, authority
        except BaseException:
            await engine.close()
            raise

    def call(self, operation, payload, identity):
        # BrowserHostService still checks identity, schema and authority for each call.
        if operation == 'context':
            result = self.service.call(operation, payload, identity)
            scope = (identity['principal'], identity['profile'], payload['session_id'])
            with self._lock:
                if self._closed or self._closing or (scope in self._scopes and self._scopes[scope] is None):
                    result['availability'] = 'paused'
                elif result['availability'] == 'unconfigured':
                    result['availability'] = 'available'
            return result
        if operation == 'open':
            # Validate the entire scope and current host permission before
            # allocating any browser process, including direct host callers.
            self.service.call('context', payload, identity)
            scope = (identity.get('principal'), identity.get('profile'), payload['session_id'])
            with self._lock:
                if self._closed or self._closing:
                    raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
                if scope not in self._scopes:
                    # Never cancel an uncertain launch and never automatically retry it.
                    future = asyncio.run_coroutine_threadsafe(self._start(scope), self.loop)
                    self._launches.append(future)
                    try:
                        self._scopes[scope] = future.result(self.timeout)
                    except BaseException:
                        self._scopes[scope] = None
                        raise BrowserHostError(503, 'BROWSER_UNKNOWN') from None
                if self._scopes[scope] is None:
                    raise BrowserHostError(503, 'BROWSER_UNKNOWN')
        return self.service.call(operation, payload, identity)

    def navigate(self, principal, profile, session_id, url):
        """Agent navigation, fenced against the same current C-B authority."""
        scope = (principal, profile, session_id)
        with self._lock:
            item = self._scopes.get(scope)
            if self._closed or self._closing or item is None:
                raise BrowserHostError(503, 'BROWSER_UNAVAILABLE')
            async def perform():
                current = await item[1].query()
                return await self.service.agent_call(principal=principal, profile=profile,
                    session_id=session_id, reference=current['session'], operation='navigate', payload={'url':url})
            return self._run(perform())

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closing = True
            # On failure leave the owner loop alive: an in-flight or uncertain
            # effect must not be represented as successful cleanup.
            for future in self._launches:
                if not future.done():
                    future.result(self.timeout)
            self._run(self.service.shutdown())
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(self.timeout)
            if self.thread.is_alive():
                raise RuntimeError('browser_cleanup_unknown')
            self.loop.close()
            self._closed = True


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
