"""Core-owned tracking projection and event acknowledgement (no calendar effects).

Task completion snapshots only affected day-plan rows into the existing task event.
Reopening restores those rows iff still untouched since completion; confirmed events
and external executions are never restarted. Existing history without a snapshot
reopens the task without guessing the former plan state.
"""
import json
from datetime import datetime, timezone


def task_replay(conn, command, args):
    from .tasks import _row
    key = args.get('request_key')
    if not key:
        return None
    for row in conn.execute('SELECT task_id,command,args_json FROM task_events ORDER BY id DESC'):
        previous = json.loads(row[2])
        if previous.get('request_key') != key:
            continue
        previous.pop('_ui26_restore_plans', None)
        same = row[1] == command and previous == args
        return {'applied': False, 'reason': 'already_recorded' if same else 'request_conflict',
                'task': _row(conn, str(args.get('task_id') or ''))}
    return None


def plan_snapshot(conn, task_id):
    from .day_plans import available
    if not available(conn):
        return []
    return [dict(row) for row in conn.execute(
        "SELECT plan_id,status FROM day_plans WHERE task_id=? AND status IN ('planned','locked')", (task_id,))]


def restore_plans(conn, task, now):
    from .day_plans import available
    if not available(conn):
        return []
    row = conn.execute("SELECT args_json FROM task_events WHERE task_id=? AND command='complete_task' "
                       'AND version=? ORDER BY id DESC LIMIT 1', (task['task_id'], task['version'])).fetchone()
    snapshot = json.loads(row[0]).get('_ui26_restore_plans', []) if row else []
    restored = []
    for plan in snapshot:
        changed = conn.execute("UPDATE day_plans SET status=?,updated_at=? WHERE plan_id=? AND task_id=? "
                               "AND status='done' AND updated_at=?",
                               (plan['status'], now.astimezone(timezone.utc).isoformat(), plan['plan_id'],
                                task['task_id'], task['completed_at'])).rowcount
        if changed:
            restored.append(plan['plan_id'])
    return restored


def manage_event_tracking(conn, args, now):
    """Mark the tracking reminder handled/unhandled, never cancel the event.

    expected_version is the native event version; expected_revision protects the
    acknowledgement. An event edit invalidates an old handled marker.
    """
    from .tasks import TaskInputError
    from .events import _row
    allowed = {'event_id', 'handled', 'expected_version', 'expected_revision', 'request_key'}
    if set(args) != allowed or type(args['handled']) is not bool:
        raise TaskInputError('event tracking needs event_id, handled, expected_version, expected_revision, request_key')
    if not isinstance(args['request_key'], str) or not args['request_key'].strip():
        raise TaskInputError('request_key is required')
    for name, minimum in (('expected_version', 1), ('expected_revision', 0)):
        if type(args[name]) is not int or args[name] < minimum:
            raise TaskInputError(name + ' is invalid')
    event = _row(conn, str(args['event_id']))
    if event is None:
        return {'applied': False, 'reason': 'not_found', 'event': None}
    if event['kind'] not in ('FIXED', 'SEMI_FIXED') or event['status'] != 'confirmed':
        return {'applied': False, 'reason': 'not_trackable', 'event': event}
    current = conn.execute('SELECT * FROM ui26_event_tracking WHERE event_id=?', (event['event_id'],)).fetchone()
    revision = current['state_revision'] if current else 0
    tracking = {'handled': bool(current and current['handled'] and current['source_version'] == event['version']),
                'state_revision': revision, 'source_version': event['version']}
    result = {'applied': False, 'reason': None, 'event': event, 'tracking': tracking}
    serialized = json.dumps(args, sort_keys=True, ensure_ascii=False)
    replay = conn.execute('SELECT payload_json FROM ui26_event_tracking_requests WHERE request_key=?',
                          (args['request_key'],)).fetchone()
    if replay:
        return dict(result, reason='already_recorded' if replay[0] == serialized else 'request_conflict')
    if args['expected_version'] != event['version'] or args['expected_revision'] != revision:
        return dict(result, reason='version_conflict')
    if args['handled'] == tracking['handled']:
        return dict(result, reason='already_in_that_status')
    stamp = now.astimezone(timezone.utc).isoformat()
    conn.execute('INSERT INTO ui26_event_tracking VALUES (?,?,?,?,?) ON CONFLICT(event_id) DO UPDATE SET '
                 'handled=excluded.handled,state_revision=excluded.state_revision,'
                 'source_version=excluded.source_version,updated_at=excluded.updated_at',
                 (event['event_id'], int(args['handled']), revision + 1, event['version'], stamp))
    conn.execute('INSERT INTO ui26_event_tracking_requests VALUES (?,?,?)',
                 (args['request_key'], serialized, event['event_id']))
    return dict(result, applied=True, tracking=dict(tracking, handled=args['handled'], state_revision=revision + 1))


def read_tracking(conn, now):
    """Full authoritative records, including reversible closed task/waiting rows."""
    from . import tasks, waiting, events
    from .subscriptions import service
    from .subscriptions.reminders import manage_subscription_reminder
    def records(table, fields, where='1=1'):
        return [dict(zip(fields, row)) for row in conn.execute(
            'SELECT ' + ','.join(fields) + ' FROM ' + table + ' WHERE ' + where)]
    event_rows = records('events', events.EVENT_FIELDS, "status='confirmed' AND kind IN ('FIXED','SEMI_FIXED')")
    for event in event_rows:
        marker = conn.execute('SELECT * FROM ui26_event_tracking WHERE event_id=?', (event['event_id'],)).fetchone()
        event['tracking'] = {'handled': bool(marker and marker['handled'] and marker['source_version'] == event['version']),
                             'state_revision': marker['state_revision'] if marker else 0,
                             'source_version': event['version']}
    waiting_rows = records('waiting', waiting.FIELDS, "status!='cancelled'")
    for item in waiting_rows:
        if item['status'] == 'done':
            previous = conn.execute("SELECT status FROM waiting_events WHERE waiting_id=? "
                                    "AND status IN ('waiting','needs_more','received') ORDER BY id DESC LIMIT 1",
                                    (item['waiting_id'],)).fetchone()
            item['restore_status'] = previous[0] if previous else 'waiting'
    return {'tasks': records('tasks', tasks.TASK_FIELDS),
            'task_groups': tasks.open_tasks(conn, now, include_snoozed=True),
            'waiting': waiting_rows,
            'waiting_groups': waiting.open_waiting(conn, now), 'events': event_rows,
            'subscriptions': service.get_subscriptions(conn, {}, now),
            'reminders': manage_subscription_reminder(conn, {'action': 'list'}, now)['reminders'],
            'as_of': now.astimezone(timezone.utc).isoformat()}


class TrackingCore:
    """Concrete in-process adapter to the actual Core Store single writer.

    Host binds each trusted principal/profile to a store it owns/has full access
    to. Legacy tasks/waiting/events/subscriptions have no row owner column.
    Never bind arbitrary users to a shared global store. No browser store paths.
    """
    def __init__(self, stores, clock=None):
        self.stores = dict(stores)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def call(self, operation, payload, identity):
        from .tasks import COMMANDS as task_commands
        from .waiting import COMMANDS as waiting_commands
        from .subscriptions.service import COMMANDS as subscription_commands
        if identity.get('authenticated') is not True or not isinstance(identity.get('principal'), str) or not identity['principal'].strip():
            raise PermissionError('trusted principal required')
        store = self.stores.get((identity['principal'], identity.get('profile')))
        if store is None:
            raise PermissionError('no authorized Core store binding')
        now = self.clock()
        if operation == 'get_task_tracking':
            if payload:
                raise ValueError('tracking read takes no fields')
            with store._lock:
                store.conn.execute('BEGIN')
                try:
                    result = read_tracking(store.conn, now)
                    store.conn.execute('COMMIT')
                except BaseException:
                    store.conn.execute('ROLLBACK')
                    raise
            return result
        if operation not in task_commands | waiting_commands | subscription_commands:
            raise ValueError('unknown tracking operation')
        return store.command(operation, payload, now)
