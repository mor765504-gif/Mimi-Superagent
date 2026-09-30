"""Reuse the canonical Store connection and its writer lock."""
import json
from contextlib import contextmanager


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def loads(value):
    return json.loads(value) if value is not None else None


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
