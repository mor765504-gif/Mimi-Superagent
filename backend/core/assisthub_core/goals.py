"""Goal aggregate owned by Core. No chat effects and no secondary database.

Connection functions run inside an existing Core transaction. GoalsService wraps
these with the existing Store writer lock/connection; migration is host-owned.
Identity must come from the trusted host, never from command arguments.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone


class GoalInputError(ValueError):
    pass


READS = {'list_goals', 'get_goal', 'summary'}
FIELDS = {
    'list_goals': {'include_deleted'}, 'get_goal': {'goal_id'}, 'summary': set(),
    'create_goal': {'title', 'sub', 'first_step', 'request_key'},
    'append_step': {'goal_id', 'title', 'request_key', 'expected_version'},
    'set_step_done': {'goal_id', 'step_id', 'done', 'request_key', 'expected_version'},
    'delete_goal': {'goal_id', 'request_key', 'expected_version'},
    'restore_goal': {'goal_id', 'request_key', 'expected_version'},
}


def _text(value, name, *, optional=False, limit=4096):
    if not isinstance(value, str) or len(value) > limit or (not optional and not value.strip()):
        raise GoalInputError(name + ' must be ' + ('text' if optional else 'nonempty text'))
    return value.strip()


def _scope(identity):
    if not isinstance(identity, dict) or identity.get('authenticated') is not True:
        raise PermissionError('trusted_identity_required')
    owner = identity.get('principal')
    if not isinstance(owner, str) or not owner.strip():
        raise PermissionError('trusted_principal_required')
    profile = identity.get('profile')
    if profile is not None and not isinstance(profile, str):
        raise PermissionError('invalid_trusted_profile')
    return owner, profile or ''


def _validate(operation, args):
    if not isinstance(operation, str) or operation not in FIELDS or not isinstance(args, dict) or set(args) - FIELDS[operation]:
        raise GoalInputError('unknown operation or arguments')
    out = dict(args)
    if operation not in READS:
        out['request_key'] = _text(out.get('request_key'), 'request_key', limit=256)
        if operation != 'create_goal':
            version = out.get('expected_version')
            if type(version) is not int or version < 1:
                raise GoalInputError('expected_version must be a positive integer')
    if operation in {'get_goal', 'append_step', 'set_step_done', 'delete_goal', 'restore_goal'}:
        out['goal_id'] = _text(out.get('goal_id'), 'goal_id', limit=256)
    if operation in {'create_goal', 'append_step'}:
        out['title'] = _text(out.get('title'), 'title')
    if operation == 'create_goal':
        out['sub'] = _text(out.get('sub', ''), 'sub', optional=True)
        first = _text(out.get('first_step', ''), 'first_step', optional=True)
        out['first_step'] = first or '想清楚第一步'
    if operation == 'set_step_done':
        out['step_id'] = _text(out.get('step_id'), 'step_id', limit=256)
        if type(out.get('done')) is not bool:
            raise GoalInputError('done must be boolean')
    if operation == 'list_goals':
        if type(out.get('include_deleted', False)) is not bool:
            raise GoalInputError('include_deleted must be boolean')
        out.setdefault('include_deleted', False)
    return out


def get_goal(conn, owner, profile, goal_id):
    row = conn.execute('SELECT * FROM mimi_goals WHERE goal_id=? AND owner=? AND profile=?',
                       (goal_id, owner, profile)).fetchone()
    if row is None:
        return None
    goal = dict(row)
    steps = conn.execute('SELECT step_id,title,position,done FROM mimi_goal_steps WHERE goal_id=? ORDER BY position',
                         (goal_id,)).fetchall()
    goal['steps'] = [{**dict(step), 'done': bool(step['done'])} for step in steps]
    total = len(steps)
    completed = sum(step['done'] for step in steps)
    goal['progress'] = {'completed': completed, 'total': total, 'ratio': completed / total if total else 0}
    return goal


def list_goals(conn, owner, profile, include_deleted=False):
    rows = conn.execute('SELECT goal_id FROM mimi_goals WHERE owner=? AND profile=?' +
                        ('' if include_deleted else ' AND deleted_at IS NULL') +
                        ' ORDER BY created_at DESC, goal_id', (owner, profile)).fetchall()
    return [get_goal(conn, owner, profile, row[0]) for row in rows]


def _receipt(args, goal, reason=None, applied=False):
    return {'applied': applied, 'reason': reason, 'goal': goal,
            'request_key': args.get('request_key'), 'replayed': False}


def _change(conn, operation, args, owner, profile, stamp):
    if operation == 'create_goal':
        goal_id, step_id = uuid.uuid4().hex, uuid.uuid4().hex
        conn.execute('INSERT INTO mimi_goals(goal_id,owner,profile,title,sub,version,created_at,updated_at) '
                     'VALUES(?,?,?,?,?,1,?,?)', (goal_id, owner, profile, args['title'], args['sub'], stamp, stamp))
        conn.execute('INSERT INTO mimi_goal_steps(step_id,goal_id,title,position,done) VALUES(?,?,?,0,0)',
                     (step_id, goal_id, args['first_step']))
        return _receipt(args, get_goal(conn, owner, profile, goal_id), applied=True)
    goal_id = args['goal_id']
    goal = get_goal(conn, owner, profile, goal_id)
    if goal is None:
        return _receipt(args, None, 'not_found')
    if goal['version'] != args['expected_version']:
        return _receipt(args, goal, 'version_conflict')
    if goal['deleted_at'] and operation != 'restore_goal':
        return _receipt(args, goal, 'deleted')
    if operation == 'restore_goal' and not goal['deleted_at']:
        return _receipt(args, goal, 'not_deleted')
    if operation == 'append_step':
        conn.execute('INSERT INTO mimi_goal_steps(step_id,goal_id,title,position,done) VALUES(?,?,?,?,0)',
                     (uuid.uuid4().hex, goal_id, args['title'], len(goal['steps'])))
    elif operation == 'set_step_done':
        step = next((s for s in goal['steps'] if s['step_id'] == args['step_id']), None)
        if step is None:
            return _receipt(args, goal, 'step_not_found')
        if step['done'] == args['done']:
            return _receipt(args, goal, 'already_set')
        conn.execute('UPDATE mimi_goal_steps SET done=? WHERE step_id=? AND goal_id=?',
                     (int(args['done']), args['step_id'], goal_id))
    deleted_at = stamp if operation == 'delete_goal' else None if operation == 'restore_goal' else goal['deleted_at']
    conn.execute('UPDATE mimi_goals SET version=version+1,updated_at=?,deleted_at=? '
                 'WHERE goal_id=? AND owner=? AND profile=? AND version=?',
                 (stamp, deleted_at, goal_id, owner, profile, args['expected_version']))
    return _receipt(args, get_goal(conn, owner, profile, goal_id), applied=True)


def execute(conn, operation, payload, identity, now=None):
    """Run under Core's transaction. Request ledger commits atomically with data."""
    owner, profile = _scope(identity)
    args = _validate(operation, payload)
    if operation == 'list_goals':
        return {'goals': list_goals(conn, owner, profile, args['include_deleted'])}
    if operation == 'get_goal':
        goal = get_goal(conn, owner, profile, args['goal_id'])
        return _receipt(args, goal, None if goal else 'not_found')
    if operation == 'summary':
        goals = list_goals(conn, owner, profile)
        total = sum(g['progress']['total'] for g in goals)
        completed = sum(g['progress']['completed'] for g in goals)
        return {'goal_count': len(goals), 'step_count': total, 'completed_step_count': completed,
                'progress': completed / total if total else 0, 'goals': goals}
    fingerprint = json.dumps([operation, args], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    row = conn.execute('SELECT fingerprint,receipt_json FROM mimi_goal_requests '
                       'WHERE owner=? AND profile=? AND request_key=?', (owner, profile, args['request_key'])).fetchone()
    if row:
        if row['fingerprint'] != fingerprint:
            return _receipt(args, None, 'request_key_conflict')
        return {**json.loads(row['receipt_json']), 'replayed': True}
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise GoalInputError('clock must include timezone')
    receipt = _change(conn, operation, args, owner, profile, now.astimezone(timezone.utc).isoformat())
    conn.execute('INSERT INTO mimi_goal_requests(owner,profile,request_key,fingerprint,receipt_json) VALUES(?,?,?,?,?)',
                 (owner, profile, args['request_key'], fingerprint, json.dumps(receipt, ensure_ascii=False)))
    return receipt


class GoalsService:
    """Concrete host adapter using the already-open Core Store single writer.

    I0 injects GoalsService(core_host.store) as app.services['mimi_goals'].
    No migration or store is created by this adapter.
    """
    def __init__(self, store):
        self.store = store

    def call(self, operation, payload, identity):
        with self.store._lock:
            self.store.conn.execute('BEGIN' if operation in READS else 'BEGIN IMMEDIATE')
            try:
                result = execute(self.store.conn, operation, payload, identity)
                self.store.conn.execute('COMMIT')
                return result
            except Exception:
                self.store.conn.execute('ROLLBACK')
                raise
