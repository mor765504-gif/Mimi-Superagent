"""Private host-state storage for custom agent definitions and session bindings."""

from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from uuid import uuid4

from server.features.preferences.feature import _profile_key
from server.shared.transport import ApiError


BASE = '/api/features/custom_agents'
_LIMITS = {'name': 60, 'role': 80, 'system_instructions': 16000, 'provider_id': 128, 'model_id': 256}
_AGENT_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')
_DEFAULTS = dict(name='', role='', system_instructions='', provider_id='', model_id='', avatar={}, status='active')


def _scope(auth):
    if (not isinstance(auth, dict) or auth.get('authenticated') is not True
            or not isinstance(auth.get('principal'), str) or not auth['principal'].strip()):
        raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity required')
    return auth['principal'], _profile_key(auth.get('profile'))


def _fields(body, *, creating=False):
    if not isinstance(body, dict) or not body or set(body) - _DEFAULTS.keys():
        raise ApiError(400, 'INVALID_AGENT', 'Expected custom agent fields only')
    fields = dict(_DEFAULTS, **body) if creating else dict(body)
    for key, limit in _LIMITS.items():
        if key not in fields:
            continue
        value = fields[key]
        if not isinstance(value, str) or len(value) > limit or '\x00' in value or (key == 'name' and not value.strip()):
            raise ApiError(400, 'INVALID_AGENT', f'Invalid {key}')
        if key != 'system_instructions':
            fields[key] = value.strip()
    if 'status' in fields and fields['status'] not in ('active', 'paused'):
        raise ApiError(400, 'INVALID_AGENT', 'Status must be active or paused')
    if 'avatar' in fields:
        avatar = fields['avatar']
        if isinstance(avatar, str) and len(avatar) <= 256:
            pass
        elif (not isinstance(avatar, dict) or len(avatar) > 16
              or any(len(key) > 32 or not isinstance(value, str) or len(value) > 128
                     for key, value in avatar.items())):
            raise ApiError(400, 'INVALID_AGENT', 'Invalid avatar')
    return fields


class CustomAgents:
    def __init__(self, root):
        self.path = Path(root) / 'custom-agents.sqlite3' if root else None

    @contextmanager
    def _db(self):
        if self.path is None:
            raise ApiError(503, 'CUSTOM_AGENTS_UNAVAILABLE', 'Private host state is not configured')
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            permissions = os.fstat(fd)
            if (not stat.S_ISREG(permissions.st_mode) or permissions.st_uid != os.getuid()
                    or permissions.st_mode & 0o077):
                raise ApiError(503, 'CUSTOM_AGENTS_UNAVAILABLE', 'Private database permissions required')
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS agents (
                    principal TEXT, profile TEXT, id TEXT, record TEXT NOT NULL,
                    PRIMARY KEY (principal, profile, id)
                );
                CREATE TABLE IF NOT EXISTS session_agents (
                    principal TEXT, profile TEXT, session_id TEXT, agent_id TEXT NOT NULL,
                    PRIMARY KEY (principal, profile, session_id)
                );
                CREATE TABLE IF NOT EXISTS legacy_imports (
                    principal TEXT, profile TEXT, legacy_key TEXT,
                    PRIMARY KEY (principal, profile, legacy_key)
                );
            """)
            yield db

    @staticmethod
    def _get(db, scope, agent_id):
        row = db.execute(
            'SELECT record FROM agents WHERE principal=? AND profile=? AND id=?',
            (*scope, agent_id),
        ).fetchone()
        if row is None:
            raise ApiError(404, 'AGENT_NOT_FOUND', 'Custom agent not found')
        return json.loads(row[0])

    def list(self, auth):
        scope = _scope(auth)
        with self._db() as db:
            rows = db.execute(
                'SELECT record FROM agents WHERE principal=? AND profile=? ORDER BY rowid', scope,
            )
            return [json.loads(row[0]) for row in rows]

    def get(self, auth, agent_id):
        scope = _scope(auth)
        if not isinstance(agent_id, str) or not _AGENT_ID.fullmatch(agent_id):
            raise ApiError(400, 'INVALID_AGENT', 'Invalid custom agent ID')
        with self._db() as db:
            return self._get(db, scope, agent_id)

    def create(self, auth, body):
        scope = _scope(auth)
        agent = {'id': f'custom-{uuid4().hex}', **_fields(body, creating=True)}
        with self._db() as db:
            db.execute('INSERT INTO agents VALUES (?, ?, ?, ?)', (*scope, agent['id'], json.dumps(agent)))
        return agent

    def edit(self, auth, agent_id, body):
        scope = _scope(auth)
        changes = _fields(body)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            agent = {**self._get(db, scope, agent_id), **changes}
            db.execute(
                'UPDATE agents SET record=? WHERE principal=? AND profile=? AND id=?',
                (json.dumps(agent), *scope, agent_id),
            )
        return agent

    def delete(self, auth, agent_id):
        scope = _scope(auth)
        with self._db() as db:
            deleted = db.execute('DELETE FROM agents WHERE principal=? AND profile=? AND id=?', (*scope, agent_id))
            if not deleted.rowcount:
                raise ApiError(404, 'AGENT_NOT_FOUND', 'Custom agent not found')
            # Keep session bindings so an old conversation cannot silently use global routing.

    def bind(self, auth, session_id, agent_id):
        scope = _scope(auth)
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._get(db, scope, agent_id)
            db.execute('INSERT OR IGNORE INTO session_agents VALUES (?, ?, ?, ?)', (*scope, session_id, agent_id))
            bound = db.execute(
                'SELECT agent_id FROM session_agents WHERE principal=? AND profile=? AND session_id=?',
                (*scope, session_id),
            ).fetchone()[0]
            if bound != agent_id:
                raise ApiError(409, 'AGENT_BINDING_MISMATCH', 'Session is bound to a different custom agent')

    def bound_id(self, auth, session_id):
        scope = _scope(auth)
        with self._db() as db:
            row = db.execute(
                'SELECT agent_id FROM session_agents WHERE principal=? AND profile=? AND session_id=?',
                (*scope, session_id),
            ).fetchone()
            return row[0] if row else None

    def migrate(self, auth, body):
        scope = _scope(auth)
        if (not isinstance(body, dict) or set(body) != {'agents'} or not isinstance(body['agents'], list)
                or len(body['agents']) > 500):
            raise ApiError(400, 'INVALID_AGENT_IMPORT', 'Expected up to 500 legacy agents')
        imported = 0
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            for draft in body['agents']:
                if not isinstance(draft, dict):
                    raise ApiError(400, 'INVALID_AGENT_IMPORT', 'Invalid legacy agent')
                legacy_id = draft.get('id')
                if not isinstance(legacy_id, str) or not _AGENT_ID.fullmatch(legacy_id):
                    legacy_id = hashlib.sha256(json.dumps(draft, sort_keys=True).encode()).hexdigest()
                marked = db.execute('INSERT OR IGNORE INTO legacy_imports VALUES (?, ?, ?)', (*scope, legacy_id))
                if not marked.rowcount:
                    continue
                raw = {key: value for key, value in draft.items() if key in _DEFAULTS}
                raw.setdefault('avatar', draft.get('wanziSpec') or draft.get('wanzi') or draft.get('avatar_spec') or draft.get('spec') or {})
                raw.setdefault('model_id', draft.get('model') or '')
                raw['status'] = 'paused' if raw.get('status') == 'paused' else 'active'
                agent = {'id': f'custom-{uuid4().hex}', **_fields(raw, creating=True)}
                db.execute('INSERT INTO agents VALUES (?, ?, ?, ?)', (*scope, agent['id'], json.dumps(agent)))
                imported += 1
        return {'imported': imported}


def register(app):
    agents = CustomAgents(app._persistent_state_root())
    app.services['custom_agents'] = agents

    @app.route('GET', BASE)
    def read(request):
        return {'agents': agents.list(request.auth)}

    @app.route('POST', BASE)
    def create(request):
        return 201, {'agent': agents.create(request.auth, request.json)}

    @app.route('PATCH', BASE + '/<agent_id>')
    def edit(request):
        return {'agent': agents.edit(request.auth, request.params['agent_id'], request.json)}

    @app.route('DELETE', BASE + '/<agent_id>')
    def delete(request):
        agents.delete(request.auth, request.params['agent_id'])
        return {'deleted': True}

    @app.route('POST', BASE + '/migrate')
    def migrate(request):
        return agents.migrate(request.auth, request.json)
