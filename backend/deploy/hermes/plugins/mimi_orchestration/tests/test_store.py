import sqlite3
import threading
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
from mimi_orchestration.contracts import ContractError


def test_reopen_and_fencing(tmp_path):
    path = tmp_path / 'state.db'
    c = sqlite3.connect(path)
    c.execute('CREATE TABLE sessions(id TEXT PRIMARY KEY)')
    migrate(c)
    c.commit()
    s = Store(c, lock=threading.RLock())
    first = s.acquire_writer('first')
    with s.atomic(first):
        s.put('tasks', 't', {'task_id': 't'})
    c.close()
    c = sqlite3.connect(path)
    migrate(c)
    c.commit()
    s = Store(c)
    assert s.get('tasks', 't') == {'task_id': 't'}
    second = s.acquire_writer('second')
    assert second > first
    with pytest.raises(ContractError, match='STALE_WRITER'):
        with s.atomic(first):
            s.put('tasks', 't', {})
    assert c.execute('SELECT count(*) FROM sessions').fetchone()[0] == 0


def test_rollback_and_host_transaction():
    c = sqlite3.connect(':memory:')
    migrate(c)
    s = Store(c)
    epoch = s.acquire_writer('one')
    with pytest.raises(RuntimeError):
        with s.atomic(epoch):
            s.put('events', 'e', {'a': 1}, immutable=True)
            raise RuntimeError('crash')
    assert s.get('events', 'e') is None
    c.execute('BEGIN')
    with pytest.raises(ContractError, match='HOST_TRANSACTION_ACTIVE'):
        with s.atomic(epoch):
            pass
    c.rollback()


def test_host_nonreentrant_lock_does_not_deadlock_nested_store_reads():
    # Keep the test bounded: a regression must fail, not hang the test process.
    import subprocess
    code = '''import sqlite3, threading
from mimi_orchestration.schema import migrate
from mimi_orchestration.store import Store
c=sqlite3.connect(':memory:'); migrate(c); c.commit()
raw=threading.Lock(); store=Store(c,lock=raw); epoch=store.acquire_writer('owner')
with store.atomic(epoch):
    store.put('tasks','t',{'task_id':'t'})
    assert store.get('tasks','t') == {'task_id':'t'}
    assert len(store.all('tasks')) == 1
    assert not raw.acquire(blocking=False), 'underlying host mutex was bypassed'
assert raw.acquire(blocking=False), 'host mutex was not released'
raw.release()
'''
    import os
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[2]))
    completed = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=3)
    assert completed.returncode == 0, completed.stderr
