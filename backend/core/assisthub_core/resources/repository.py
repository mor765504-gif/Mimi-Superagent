"""Reuse the canonical Store connection and its writer lock."""
import json
from contextlib import contextmanager
from ..research.repository import check_commit_fence


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def loads(value):
    return json.loads(value) if value is not None else None


@contextmanager
def transaction(store):
    with store._lock:
        store.conn.execute('BEGIN IMMEDIATE')
        try:
            check_commit_fence(store)
            yield store.conn
            check_commit_fence(store)
            store.conn.execute('COMMIT')
        except BaseException:
            store.conn.execute('ROLLBACK')
            raise
