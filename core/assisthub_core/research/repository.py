"""Only instantiated inside the Core writer process with its existing Store."""
import json
from contextlib import contextmanager


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


@contextmanager
def transaction(store):
    with store._lock:
        store.conn.execute("BEGIN IMMEDIATE")
        try:
            yield store.conn
            store.conn.execute("COMMIT")
        except BaseException:
            store.conn.execute("ROLLBACK")
            raise
