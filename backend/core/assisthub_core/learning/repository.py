"""Short transactions on the already-owned Core writer; never opens SQLite."""
from contextlib import contextmanager


@contextmanager
def transaction(store):
    with store._lock:
        store.conn.execute('BEGIN IMMEDIATE')
        try:
            yield store.conn
            store.conn.execute('COMMIT')
        except BaseException:
            store.conn.execute('ROLLBACK')
            raise
