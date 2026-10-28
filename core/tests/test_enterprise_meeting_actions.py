import sqlite3
from pathlib import Path
from datetime import datetime, timezone
import os
import subprocess
import sys
import pytest
from assisthub_core.enterprise_meetings.actions import prepare, execute, execute_core
from assisthub_core.enterprise_meetings.action_repository import ActionRepository
from assisthub_core.store import Store

SQL = Path(__file__).parents[1] / 'assisthub_core/enterprise_meetings/actions.pending.sql'
B = {'tenant': 't', 'proposal': 'p', 'revision': 1, 'assignee': 'a', 'task': {'title': 'work'}}
ALLOW = lambda binding: True

class Port:
    def __init__(self):
        self.effects = {}
        self.fail_after = False
        self.calls = 0
    def create(self, key, binding):
        self.calls += 1
        self.effects[key] = {'task_id': 'task-1'}
        if self.fail_after:
            raise RuntimeError('lost response')
        return self.effects[key]
    def lookup(self, key, binding):
        return self.effects.get(key)

def setup(tmp_path):
    conn = sqlite3.connect(tmp_path / 'core.db')
    conn.executescript(SQL.read_text())
    return conn, ActionRepository(conn)

def test_replay_conflict_and_reopen(tmp_path):
    c, r = setup(tmp_path); p = Port()
    prepare(r, 'k', B, ALLOW); c.commit()
    result = execute(r, 'k', B, ALLOW, p); c.commit()
    assert result['state'] == 'complete'
    c.close(); c = sqlite3.connect(tmp_path / 'core.db'); r = ActionRepository(c)
    assert execute(r, 'k', B, ALLOW, p) == result
    assert p.calls == 1
    with pytest.raises(ValueError): prepare(r, 'k', {**B, 'assignee': 'b'}, ALLOW)
    with pytest.raises(PermissionError): execute(r, 'k', B, lambda _: False, p)
    c.close()

def test_lost_response_recovers_without_resend(tmp_path):
    c, r = setup(tmp_path); p = Port(); p.fail_after = True
    prepare(r, 'k', B, ALLOW); c.commit()
    assert execute(r, 'k', B, ALLOW, p)['state'] == 'unknown'; c.commit()
    c.close(); c = sqlite3.connect(tmp_path / 'core.db'); r = ActionRepository(c)
    assert execute(r, 'k', B, ALLOW, p)['task_id'] == 'task-1'
    assert p.calls == 1
    c.close()

def test_unknown_absence_never_resends(tmp_path):
    c, r = setup(tmp_path); p = Port()
    prepare(r, 'k', B, ALLOW); c.commit()
    r.unknown('k'); c.commit()
    assert execute(r, 'k', B, ALLOW, p)['state'] == 'unknown'
    assert p.calls == 0
    c.close()

def test_crash_before_association_lookup(tmp_path):
    c, r = setup(tmp_path); p = Port()
    prepare(r, 'k', B, ALLOW); c.commit()
    p.create('k', B)
    assert execute(r, 'k', B, ALLOW, p, recover=True)['task_id'] == 'task-1'
    assert p.calls == 1
    c.close()


NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)


def test_real_core_task_association_replay_and_rollback(tmp_path):
    with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
        c = store.conn
        c.executescript(SQL.read_text())
        r = ActionRepository(c)
        with pytest.raises(RuntimeError, match='transaction'):
            execute_core(r, 'k', B, ALLOW, NOW)
        c.execute('BEGIN IMMEDIATE')
        first = execute_core(r, 'k', B, ALLOW, NOW)
        c.rollback()
        assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 0
        assert r.get('k') is None
        c.execute('BEGIN IMMEDIATE')
        first = execute_core(r, 'k', B, ALLOW, NOW)
        c.commit()
        c.execute('BEGIN IMMEDIATE')
        assert execute_core(r, 'k', B, ALLOW, NOW) == first
        with pytest.raises(ValueError, match='intent conflict'):
            execute_core(r, 'k', {**B, 'assignee': 'other'}, ALLOW, NOW)
        c.rollback()
        assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1


def test_real_process_death_after_committed_task_recovers_by_key(tmp_path):
    db = tmp_path / 'core.db'
    with Store(db, tmp_path / 'blobs') as store:
        store.conn.executescript(SQL.read_text())
    script = '''
import os, sqlite3
from datetime import datetime, timezone
from assisthub_core import tasks
from assisthub_core.enterprise_meetings.actions import prepare
from assisthub_core.enterprise_meetings.action_repository import ActionRepository
binding = {"tenant":"t", "proposal":"p", "revision":1, "assignee":"a", "task":{"title":"work"}}
c = sqlite3.connect(os.environ["TEST_DB"])
c.execute("BEGIN IMMEDIATE")
prepare(ActionRepository(c), "k", binding, lambda _: True)
tasks.record_task(c, {"title":"work", "request_key":"k", "_meeting_action_binding":binding}, datetime(2026, 10, 28, tzinfo=timezone.utc))
c.commit()
os._exit(23)
'''
    env = dict(os.environ, TEST_DB=str(db))
    process = subprocess.run([sys.executable, '-c', script], env=env, check=False)
    assert process.returncode == 23
    with Store(db, tmp_path / 'blobs') as store:
        c = store.conn
        r = ActionRepository(c)
        assert r.get('k')['state'] == 'pending'
        c.execute('BEGIN IMMEDIATE')
        result = execute_core(r, 'k', B, ALLOW, NOW)
        c.commit()
        assert result['state'] == 'complete'
        assert result['receipt']['reason'] == 'already_recorded'
        assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
        assert c.execute("SELECT count(*) FROM task_events WHERE command='record_task'").fetchone()[0] == 1


def test_real_core_unknown_absence_and_foreign_key_collision(tmp_path):
    from assisthub_core import tasks
    with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
        c = store.conn
        c.executescript(SQL.read_text())
        r = ActionRepository(c)
        c.execute('BEGIN IMMEDIATE')
        prepare(r, 'unknown', B, ALLOW)
        r.unknown('unknown')
        assert execute_core(r, 'unknown', B, ALLOW, NOW)['state'] == 'unknown'
        tasks.record_task(c, {'title': 'work', 'request_key': 'foreign'}, NOW)
        with pytest.raises(ValueError, match='not bound'):
            execute_core(r, 'foreign', B, ALLOW, NOW)
        c.rollback()


def test_real_core_failed_association_rolls_back_task(tmp_path, monkeypatch):
    with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
        c = store.conn
        c.executescript(SQL.read_text())
        r = ActionRepository(c)
        def fail(*args):
            raise RuntimeError('association failed')
        monkeypatch.setattr(r, 'complete', fail)
        c.execute('BEGIN IMMEDIATE')
        with pytest.raises(RuntimeError, match='association failed'):
            execute_core(r, 'k', B, ALLOW, NOW)
        assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
        c.rollback()
        assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 0
        assert c.execute('SELECT count(*) FROM task_events').fetchone()[0] == 0
        assert r.get('k') is None


def test_host_confirmation_concurrency_restart_and_authorization(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from assisthub_core.enterprise_meetings.actions import ConfirmationService

    db, blobs = tmp_path / 'core.db', tmp_path / 'blobs'
    minute = {'text': 'work', 'sources': [{'transcript_id': 'tr', 'revision': 1}]}
    request = {'idempotency_key': 'intent-1', 'minute': minute, 'assignee': 'a', 'deadline': '2026-11-01'}
    identity = {'tenant': 't', 'allowed': True}
    def resolve(conn, who, value, assignee, deadline):
        if value != minute or deadline != '2026-11-01':
            raise ValueError('stale proposal')
        return {'tenant': who['tenant'], 'proposal': 'p', 'revision': 1,
                'assignee': assignee, 'task': {'title': value['text'], 'due': deadline}}
    def service(store):
        return ConfirmationService(store, lambda who: who['tenant'], resolve,
                                   lambda who, binding, operation: who['allowed'], lambda: NOW)
    with Store(db, blobs) as store:
        store.conn.executescript(SQL.read_text())
        svc = service(store)
        barrier = Barrier(8)
        def confirm():
            barrier.wait()
            return svc.confirm(identity, request)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: confirm(), range(8)))
        assert all(result == results[0] for result in results)
        assert results[0]['status'] == 'created'
        assert store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
        assert store.conn.execute("SELECT count(*) FROM task_events WHERE command='record_task'").fetchone()[0] == 1
        with pytest.raises(ValueError, match='intent conflict'):
            svc.confirm(identity, {**request, 'assignee': 'other'})
        with pytest.raises(ValueError, match='stale proposal'):
            svc.confirm(identity, {**request, 'minute': {'text': 'changed'}})
        with pytest.raises(PermissionError):
            svc.receipt_by_key({'tenant': 't', 'allowed': False}, 'intent-1')
        with pytest.raises(ValueError):
            svc.receipt({'tenant': 'another', 'allowed': True}, results[0]['receipt_id'])
    with Store(db, blobs) as store:
        svc = service(store)
        assert svc.receipt_by_key(identity, 'intent-1') == results[0]
        assert svc.receipt(identity, results[0]['receipt_id']) == results[0]
        assert svc.receipt_by_key(identity, 'absent') is None
        assert store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1


def test_host_unknown_absence_never_creates(tmp_path):
    from assisthub_core.enterprise_meetings.actions import ConfirmationService
    with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
        store.conn.executescript(SQL.read_text())
        svc = ConfirmationService(store, lambda who: who, lambda *args: B,
                                  lambda *args: True, lambda: NOW)
        key = svc._id('t', 'k')
        store.conn.execute('BEGIN IMMEDIATE')
        repo = ActionRepository(store.conn)
        prepare(repo, key, B, ALLOW)
        repo.unknown(key)
        store.conn.commit()
        args = {'idempotency_key': 'k', 'minute': {}, 'assignee': 'a', 'deadline': '2026-11-01'}
        assert svc.confirm('t', args)['status'] == 'unknown'
        assert svc.receipt_by_key('t', 'k')['status'] == 'unknown'
        assert store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 0


def test_minutes_resolver_exact_immutable_action():
    from assisthub_core.enterprise_meetings.actions import minutes_resolver
    view = {'transcript': {'transcript_id': 'tr', 'revision': 1,
                           'segments': [{'text': 'source', 'start_ms': 0, 'end_ms': 10}]},
            'sections': {'actions': [{'text': 'work', 'segmentIndexes': [0]}]}}
    class Minutes:
        def load(self, request):
            assert request == {'transcript_id': 'tr', 'revision': 1}
            return view
    resolve = minutes_resolver(lambda conn, identity: Minutes(), lambda identity: identity)
    minute = {'text': 'work', 'sources': [{'transcript_id': 'tr', 'revision': 1,
                                           'text': 'source', 'start_ms': 0, 'end_ms': 10}]}
    binding = resolve(None, 't', minute, 'a', '2026-11-01')
    assert binding['revision'] == 1 and binding['task'] == {'title': 'work', 'due': '2026-11-01'}
    with pytest.raises(ValueError, match='proposal'):
        resolve(None, 't', {**minute, 'text': 'forged'}, 'a', '2026-11-01')
    view['sections']['actions'].append(view['sections']['actions'][0])
    with pytest.raises(ValueError, match='uniquely'):
        resolve(None, 't', minute, 'a', '2026-11-01')


def test_host_revocation_at_effect_boundary_rolls_back(tmp_path):
    from assisthub_core.enterprise_meetings.actions import ConfirmationService
    with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
        store.conn.executescript(SQL.read_text())
        checks = []
        def authority(identity, binding, operation):
            checks.append(operation)
            return operation != 'confirm' or checks.count('confirm') == 1
        svc = ConfirmationService(store, lambda who: who, lambda *args: B, authority, lambda: NOW)
        args = {'idempotency_key': 'k', 'minute': {}, 'assignee': 'a', 'deadline': '2026-11-01'}
        with pytest.raises(PermissionError):
            svc.confirm('t', args)
        assert store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 0
        assert store.conn.execute('SELECT count(*) FROM meeting_action_intents').fetchone()[0] == 0
