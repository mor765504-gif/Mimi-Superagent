"""Authenticated explicit meeting operations for the existing App and Core."""
import hashlib
import json
import sqlite3
import threading
from copy import deepcopy

from .mimi_collaboration_features import MeetingAdmission, PreparedMinutes, HermesMinutesProvider, meeting_options


class MeetingRuntime:
    def __init__(self, app, enterprise, kernel):
        if enterprise.app is not app or kernel.adapter is None:
            raise ValueError('bound_enterprise_and_kernel_required')
        self.app, self.owner, self.kernel = app, enterprise, kernel
        self.lock = threading.RLock()
        self.admission = None
        self.prepared = PreparedMinutes(enterprise, self._generate)
        self.service = app.services['enterprise']
        self.previous_generator = self.service.minutes_generator
        self.service.minutes_generator = self.prepared
        self.previous_meetings = app.services.get('enterprise_meetings')
        self.meetings_config = meeting_options(enterprise)['enterprise_meetings']
        app.services['enterprise_meetings'] = self.meetings_config
        self.closed = False

    def available(self, auth):
        facts=self.owner._identity()
        if not isinstance(auth,dict) or auth.get('authenticated') is not True or (auth.get('principal'),auth.get('profile')) != (self.owner.principal,self.owner.profile):
            raise PermissionError('meeting_identity_required')
        return self.owner.ownership.sessions(facts)

    def _source(self, auth, selected=None):
        owner = self.owner
        facts = owner._identity()
        if not isinstance(auth,dict) or auth.get('authenticated') is not True or (auth.get('principal'),auth.get('profile')) != (owner.principal,owner.profile):
            raise PermissionError('meeting_identity_required')
        sessions = owner.ownership.sessions(facts)
        current = owner._native
        if selected is not None and selected not in sessions:
            raise PermissionError('meeting_session_not_owned')
        if selected is not None and current and current['chat'] != selected:
            raise PermissionError('meeting_source_changed')
        sid = selected or (current['chat'] if current and current['chat'] in sessions else (sessions[0] if len(sessions)==1 else None))
        if sid is None:
            raise PermissionError('meeting_current_session_required')
        valid = False
        if current and current['chat'] == sid:
            with owner.bindings.session_context(current['selector']) as source:
                valid = source is not None
        if not valid:
            db, _ = owner.ownership._store(facts)
            with owner.ownership.hold(facts,sid):
                rows = db._read_all("SELECT id FROM messages WHERE session_id=? AND role='user' ORDER BY id DESC LIMIT 1",(sid,))
            if len(rows) != 1:
                raise PermissionError('meeting_real_user_event_required')
            owner.activate(auth,sid,str(rows[0]['id']))
        owner._select(auth)
        if self.admission is None or self.admission._authority is not owner._authority:
            if self.admission is not None: self.admission.close()
            self.admission = MeetingAdmission(owner)
        return sid

    def select_source(self, auth, session_id):
        with self.lock:
            if self.closed: raise RuntimeError('meeting_runtime_closed')
            sid=self._source(auth,session_id)
            self._record('select_source',{'session_id':sid},sid)
            return {'selected':True}

    def _record(self, operation, args, sid):
        # The actual operation is recorded as a digest, not fabricated chat text.
        digest = hashlib.sha256(json.dumps(args,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
        with sqlite3.connect(self.admission.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS meeting_operation_attempts (id INTEGER PRIMARY KEY, account TEXT NOT NULL, principal TEXT NOT NULL, session TEXT NOT NULL, operation TEXT NOT NULL, arguments_sha256 TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)')
            db.execute('INSERT INTO meeting_operation_attempts(account,principal,session,operation,arguments_sha256) VALUES(?,?,?,?,?)', (self.owner.account,self.owner.principal,sid,operation,digest))

    def _generate(self, snapshot):
        owner = self.owner
        facts = owner._identity()
        if self.admission is None:
            raise PermissionError('meeting_source_unavailable')
        # C1's held route and current source establish ownership of this API
        # session. API-created sessions need not have gateway-origin metadata.
        # Do not retain either authority fence across the model invocation.
        with self.admission._held(facts):
            native = owner._native
            if native is None: raise PermissionError('meeting_source_unavailable')
            sid = native['chat']
            db = self.kernel.adapter._ensure_session_db()
            expected, _ = owner.ownership._store(facts)
            if getattr(db, '_db', db) is not getattr(expected, '_db', expected):
                raise PermissionError('meeting_native_store_mismatch')
            row = db.get_session(sid) if db is not None else None
            if (not isinstance(row,dict) or row.get('id') != sid or row.get('source') != 'api_server'
                    or row.get('profile_name') not in (None, owner.profile)
                    or row.get('user_id') not in (None, owner.principal)):
                raise PermissionError('meeting_native_runtime_unavailable')
            session_key = row.get('session_key') or None
            session_model = row.get('model') or None
        # The native adapter explicitly falls back to session_id for an absent
        # gateway key and resolves the configured model when no override exists.
        provider = HermesMinutesProvider(self.kernel.adapter,session_id=sid,gateway_session_key=session_key,session_model=session_model)
        return provider(snapshot)

    def call(self, operation, args, auth):
        if type(args) is not dict: raise ValueError('invalid_meeting_request')
        owner = self.owner
        with self.lock:
            if self.closed: raise RuntimeError('meeting_runtime_closed')
            sid = self._source(auth)
            self._record(operation,args,sid)
            admission = self.admission
            if operation == 'create':
                if set(args) != {'transcript_id','segments'}: raise ValueError('invalid_meeting_create')
                try:
                    admission.create(auth,args['transcript_id'])
                except PermissionError:
                    # A prior create may have reserved ownership before a lost
                    # or rejected save. Recover only an owned, absent object.
                    with admission._held(auth):
                        with sqlite3.connect(admission.path) as journal:
                            owned=journal.execute('SELECT 1 FROM owned WHERE account=? AND principal=? AND profile=? AND transcript=?',(*admission._scope(),args['transcript_id'])).fetchone()
                        with owner.core.store._lock:
                            existing=owner.core.store.conn.execute('SELECT 1 FROM enterprise_transcript_revisions WHERE domain_id=? AND transcript_id=? LIMIT 1',(owner.account,args['transcript_id'])).fetchone()
                    if not owned or existing: raise
                    admission.admit(auth,args['transcript_id'],'save_transcript')
                request = dict(transcript_id=args['transcript_id'],expected_revision=0,segments=deepcopy(args['segments']))
                operation = 'save_transcript'
            else:
                request = deepcopy(args)
                if operation in ('load_transcript','save_transcript','get_minutes'):
                    if operation == 'get_minutes': admission.admit(auth,args.get('transcript_id'),'load_transcript')
                    admission.admit(auth,args.get('transcript_id'),operation)
                elif operation == 'confirm_action':
                    admission.admit_confirmation(auth,args.get('minute'),args.get('assignee'),args.get('deadline'))
                elif operation in ('receipt','receipt_by_key'):
                    admission.renew(auth)
                else: raise ValueError('invalid_meeting_operation')
            selector = owner._select(auth)
        # Never hold the owner lock or Core effect fence over model calls.
        if operation == 'get_minutes': self.prepared.prepare(auth,request['transcript_id'],request['revision'])
        return owner.client.call('enterprise_meetings',dict(selector=selector,operation=operation,args=request))

    def close(self):
        with self.lock:
            if self.closed: return
            self.closed = True
            if self.admission: self.admission.close()
            if self.service.minutes_generator is self.prepared: self.service.minutes_generator = self.previous_generator
            if self.app.services.get('meeting_workspace') is self: self.app.services.pop('meeting_workspace',None)
            if self.app.services.get('enterprise_meetings') is self.meetings_config:
                if self.previous_meetings is None: self.app.services.pop('enterprise_meetings',None)
                else: self.app.services['enterprise_meetings'] = self.previous_meetings


def mount(app, enterprise, kernel):
    if 'meeting_workspace' in app.services: raise ValueError('meeting_workspace_already_mounted')
    runtime = MeetingRuntime(app, enterprise, kernel)
    app.services['meeting_workspace'] = runtime
    return runtime.close
