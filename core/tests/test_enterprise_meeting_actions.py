import sqlite3
from datetime import datetime, timezone
import os
import subprocess
import textwrap
import sys
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import mock
from assisthub_core.enterprise_meetings.actions import prepare, execute, execute_core
from assisthub_core.enterprise_meetings.action_repository import ActionRepository
from assisthub_core.store import Store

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
    with Store(tmp_path / 'core.db', tmp_path / 'blobs'):
        pass
    conn = sqlite3.connect(tmp_path / 'core.db')
    return conn, ActionRepository(conn)






NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)


class ConvertedTests(unittest.TestCase):
    def test_replay_conflict_and_reopen(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        c, r = setup(tmp_path); p = Port()
        prepare(r, 'k', B, ALLOW); c.commit()
        result = execute(r, 'k', B, ALLOW, p); c.commit()
        assert result['state'] == 'complete'
        c.close(); c = sqlite3.connect(tmp_path / 'core.db'); r = ActionRepository(c)
        assert execute(r, 'k', B, ALLOW, p) == result
        assert p.calls == 1
        with self.assertRaises(ValueError): prepare(r, 'k', {**B, 'assignee': 'b'}, ALLOW)
        with self.assertRaises(PermissionError): execute(r, 'k', B, lambda _: False, p)
        c.close()

    def test_lost_response_recovers_without_resend(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        c, r = setup(tmp_path); p = Port(); p.fail_after = True
        prepare(r, 'k', B, ALLOW); c.commit()
        assert execute(r, 'k', B, ALLOW, p)['state'] == 'unknown'; c.commit()
        c.close(); c = sqlite3.connect(tmp_path / 'core.db'); r = ActionRepository(c)
        assert execute(r, 'k', B, ALLOW, p)['task_id'] == 'task-1'
        assert p.calls == 1
        c.close()

    def test_unknown_absence_never_resends(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        c, r = setup(tmp_path); p = Port()
        prepare(r, 'k', B, ALLOW); c.commit()
        r.unknown('k'); c.commit()
        assert execute(r, 'k', B, ALLOW, p)['state'] == 'unknown'
        assert p.calls == 0
        c.close()

    def test_crash_before_association_lookup(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        c, r = setup(tmp_path); p = Port()
        prepare(r, 'k', B, ALLOW); c.commit()
        p.create('k', B)
        assert execute(r, 'k', B, ALLOW, p, recover=True)['task_id'] == 'task-1'
        assert p.calls == 1
        c.close()

    def test_real_core_task_association_replay_and_rollback(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
            c = store.conn
            r = ActionRepository(c)
            with self.assertRaisesRegex(RuntimeError, 'transaction'):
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
            with self.assertRaisesRegex(ValueError, 'intent conflict'):
                execute_core(r, 'k', {**B, 'assignee': 'other'}, ALLOW, NOW)
            c.rollback()
            assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1

    def test_real_process_death_after_committed_task_recovers_by_key(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        db = tmp_path / 'core.db'
        with Store(db, tmp_path / 'blobs'):
            pass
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
        script = textwrap.dedent(script)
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

    def test_real_core_unknown_absence_and_foreign_key_collision(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        from assisthub_core import tasks
        with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
            c = store.conn
            r = ActionRepository(c)
            c.execute('BEGIN IMMEDIATE')
            prepare(r, 'unknown', B, ALLOW)
            r.unknown('unknown')
            assert execute_core(r, 'unknown', B, ALLOW, NOW)['state'] == 'unknown'
            tasks.record_task(c, {'title': 'work', 'request_key': 'foreign'}, NOW)
            with self.assertRaisesRegex(ValueError, 'not bound'):
                execute_core(r, 'foreign', B, ALLOW, NOW)
            c.rollback()

    def test_real_core_failed_association_rolls_back_task(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
            c = store.conn
            r = ActionRepository(c)
            def fail(*args):
                raise RuntimeError('association failed')
            self.enterContext(mock.patch.object(r, 'complete', fail))
            c.execute('BEGIN IMMEDIATE')
            with self.assertRaisesRegex(RuntimeError, 'association failed'):
                execute_core(r, 'k', B, ALLOW, NOW)
            assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1
            c.rollback()
            assert c.execute('SELECT count(*) FROM tasks').fetchone()[0] == 0
            assert c.execute('SELECT count(*) FROM task_events').fetchone()[0] == 0
            assert r.get('k') is None

    def test_host_confirmation_concurrency_restart_and_authorization(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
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
            with self.assertRaisesRegex(ValueError, 'intent conflict'):
                svc.confirm(identity, {**request, 'assignee': 'other'})
            with self.assertRaisesRegex(ValueError, 'stale proposal'):
                svc.confirm(identity, {**request, 'minute': {'text': 'changed'}})
            with self.assertRaises(PermissionError):
                svc.receipt_by_key({'tenant': 't', 'allowed': False}, 'intent-1')
            with self.assertRaises(ValueError):
                svc.receipt({'tenant': 'another', 'allowed': True}, results[0]['receipt_id'])
        with Store(db, blobs) as store:
            svc = service(store)
            assert svc.receipt_by_key(identity, 'intent-1') == results[0]
            assert svc.receipt(identity, results[0]['receipt_id']) == results[0]
            assert svc.receipt_by_key(identity, 'absent') is None
            assert store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 1

    def test_host_unknown_absence_never_creates(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        from assisthub_core.enterprise_meetings.actions import ConfirmationService
        with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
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

    def test_minutes_resolver_exact_immutable_action(self):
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
        with self.assertRaisesRegex(ValueError, 'proposal'):
            resolve(None, 't', {**minute, 'text': 'forged'}, 'a', '2026-11-01')
        view['sections']['actions'].append(view['sections']['actions'][0])
        with self.assertRaisesRegex(ValueError, 'uniquely'):
            resolve(None, 't', minute, 'a', '2026-11-01')

    def test_host_revocation_at_effect_boundary_rolls_back(self):
        tmp_path = Path(self.enterContext(TemporaryDirectory()))
        from assisthub_core.enterprise_meetings.actions import ConfirmationService
        with Store(tmp_path / 'core.db', tmp_path / 'blobs') as store:
            checks = []
            def authority(identity, binding, operation):
                checks.append(operation)
                return operation != 'confirm' or checks.count('confirm') == 1
            svc = ConfirmationService(store, lambda who: who, lambda *args: B, authority, lambda: NOW)
            args = {'idempotency_key': 'k', 'minute': {}, 'assignee': 'a', 'deadline': '2026-11-01'}
            with self.assertRaises(PermissionError):
                svc.confirm('t', args)
            assert store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0] == 0
            assert store.conn.execute('SELECT count(*) FROM meeting_action_intents').fetchone()[0] == 0
