"""C1 task command admission and transactional inbox event outbox."""
from datetime import datetime, timezone
from assisthub_core.tasks import COMMANDS

TASK_COMMANDS = frozenset(('record_task','complete_task','reopen_task','snooze','reschedule_task','update_task'))


def install_locked(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS mimi_inbox_task_owner (task_id TEXT PRIMARY KEY, principal TEXT NOT NULL, profile TEXT NOT NULL, session_id TEXT NOT NULL, seat_id TEXT NOT NULL, generation INTEGER NOT NULL)')
    conn.execute('CREATE TABLE IF NOT EXISTS mimi_inbox_task_pending (event_id INTEGER PRIMARY KEY, delivered INTEGER NOT NULL DEFAULT 0)')
    conn.execute('CREATE TRIGGER IF NOT EXISTS mimi_inbox_task_event AFTER INSERT ON task_events WHEN EXISTS (SELECT 1 FROM mimi_inbox_task_owner WHERE task_id=NEW.task_id) BEGIN INSERT OR IGNORE INTO mimi_inbox_task_pending(event_id) VALUES(NEW.id); END')


def command_locked(store, operation, payload, identity, sid, seat, generation, now=None):
    """Run only a fixed task command while caller holds its C1 Store fence."""
    if operation not in TASK_COMMANDS: raise ValueError('task_command_required')
    conn=store.conn
    scope=(identity['principal'],identity['profile'],sid,seat,generation)
    conn.execute('BEGIN IMMEDIATE')
    try:
        if operation != 'record_task':
            row=conn.execute('SELECT principal,profile,session_id,seat_id,generation FROM mimi_inbox_task_owner WHERE task_id=?',(payload.get('task_id'),)).fetchone()
            if row is None or tuple(row)!=scope: raise PermissionError('task_source_scope_denied')
        receipt=COMMANDS[operation](conn,dict(payload),now or datetime.now(timezone.utc))
        event=None
        if receipt.get('applied'):
            task_id=receipt['task']['task_id']
            if operation == 'record_task':
                conn.execute('INSERT INTO mimi_inbox_task_owner VALUES (?,?,?,?,?,?)',(task_id,*scope))
            event=conn.execute('SELECT id FROM task_events WHERE task_id=? AND version=? ORDER BY id DESC LIMIT 1',(task_id,receipt['task']['version'])).fetchone()
            if event is None: raise RuntimeError('task_event_missing')
            event=event[0]
            conn.execute('INSERT OR IGNORE INTO mimi_inbox_task_pending (event_id) VALUES (?)',(event,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return receipt,event
