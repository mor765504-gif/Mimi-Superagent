"""All wire paths/fields here are synthetic, not platform documentation."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import threading
import time
from urllib.parse import urlencode

SECRET = 'synthetic-client-secret'
ACCESS = 'synthetic-access-token'
REFRESH = 'synthetic-refresh-token'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class StateStore:
    def __init__(self):
        self.rows = {}
        self.lock = threading.Lock()

    def put(self, state, pending):
        with self.lock:
            if state in self.rows:
                raise ValueError('state collision')
            self.rows[state] = pending

    def consume(self, state):
        with self.lock:
            return self.rows.pop(state, None)


class TokenStore:
    def __init__(self, token=None):
        self.token = token
        self.lock = threading.RLock()
        self.writes = []

    def exclusive(self, ref):
        return self.lock

    def load(self, ref):
        return self.token

    def save(self, ref, token):
        self.token = token
        self.writes.append(token)


class JobStore:
    def __init__(self):
        self.rows = {}
        self.locks = {}
        self.guard = threading.Lock()

    def _lock(self, key):
        with self.guard:
            return self.locks.setdefault(key, threading.RLock())

    def action_lock(self, action_id):
        return self._lock(('action', action_id))

    def attempt_lock(self, attempt_id):
        return self._lock(('attempt', attempt_id))

    def find_action(self, action_id):
        return next((row for row in self.rows.values() if row.action_id == action_id), None)

    def get(self, attempt_id):
        return self.rows[attempt_id]

    def save(self, attempt):
        self.rows[attempt.job.attempt_id] = attempt


class ApprovalPort:
    def __init__(self):
        self.rows = {}

    def verify(self, action_id, body_hash):
        return deepcopy(self.rows.get(action_id, {}))


class UsageSink:
    def __init__(self):
        self.rows = {}

    def record_once(self, attempt_id, record):
        self.rows.setdefault(attempt_id, record)
        return 'usage:' + attempt_id


class Transport:
    def __init__(self):
        self.calls = []
        self.replies = {}
        self.hook = None
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    def request(self, method, url, *, headers, data):
        from adapters.workbuddy.client import TransportResponse
        with self.lock:
            self.calls.append((method, url, dict(headers), deepcopy(data)))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            if self.hook:
                self.hook(url, data)
            reply = self.replies.get(url, {})
            if callable(reply):
                reply = reply(data)
            if isinstance(reply, BaseException):
                raise reply
            if isinstance(reply, TransportResponse):
                return reply
            return TransportResponse(200, deepcopy(reply))
        finally:
            with self.lock:
                self.active -= 1

    def count(self, operation):
        return sum(call[1] == 'https://synthetic.invalid/' + operation for call in self.calls)


def binding(**overrides):
    from adapters.workbuddy.auth import WorkBuddyBinding, SCOPE_READ, SCOPE_INVOKE
    from adapters.workbuddy.client import Endpoint
    names = ('token', 'status', 'history', 'task', 'artifacts', 'send', 'cancel')
    endpoints = {name: Endpoint('POST', 'https://synthetic.invalid/' + name,
                              lambda data: dict(data), lambda data: dict(data)) for name in names}
    values = dict(client_id='synthetic-client', redirect_uri='https://callback.invalid:9443/oauth',
                  explicit_scopes=frozenset((SCOPE_READ, SCOPE_INVOKE)), token_store_ref='synthetic-store',
                  credential_ref='synthetic-credential', authorize_url='https://synthetic.invalid/authorize',
                  token_url='https://synthetic.invalid/token', endpoints=endpoints, pkce_supported=False)
    values.update(overrides)
    return WorkBuddyBinding(**values)


def callback(request, **overrides):
    args = dict(state=request.state, code='synthetic-code')
    args.update(overrides)
    return 'https://callback.invalid:9443/oauth?' + urlencode(args)


def setup(scopes=None, expires_at=None):
    from adapters.workbuddy.auth import TokenRecord, TokenManager, SCOPE_READ, SCOPE_INVOKE
    from adapters.workbuddy.client import WorkBuddyClient
    from adapters.workbuddy.actions import WorkBuddyActions
    clock, transport = Clock(), Transport()
    token_store = TokenStore(TokenRecord(ACCESS, REFRESH, frozenset(scopes or (SCOPE_READ, SCOPE_INVOKE)), expires_at))
    bind = binding()
    manager = TokenManager(bind, transport=transport, token_store=token_store,
                           secret_reader=lambda ref: SECRET, clock=clock)
    client = WorkBuddyClient(bind, token_manager=manager, transport=transport)
    approvals, jobs, usage = ApprovalPort(), JobStore(), UsageSink()
    actions = WorkBuddyActions(approval_port=approvals, job_store=jobs, client=client,
                              clock=clock, usage_sink=usage)
    return clock, transport, token_store, manager, client, approvals, jobs, usage, actions


def approved(port, *, text='整理复制件', target='synthetic-assistant', workdir_ref='synthetic-test-dir',
             action_id='synthetic-action', expires_at=2000.0, kind='explicit'):
    from adapters.workbuddy.actions import message_body_hash
    digest = message_body_hash(text, target, workdir_ref, expires_at)
    row = dict(action_id=action_id, body_hash=digest, expires_at=expires_at)
    port.rows[action_id] = dict(approved=True, binding_hash=digest, expires_at=expires_at,
                               kind=kind, expected_artifact_refs=('artifact:copy',))
    return row
