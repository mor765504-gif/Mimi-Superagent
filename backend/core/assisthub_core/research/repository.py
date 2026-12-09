"""Only instantiated inside the Core writer process with its existing Store."""
import json
from contextlib import contextmanager
from contextvars import ContextVar


_commit_fence = ContextVar('core_p34_commit_fence', default=None)


@contextmanager
def commit_fence(store, check):
    """Host-only turn check, evaluated under the business transaction's lock.

    Never holds the Store lock around service/file/network work. The ContextVar
    belongs to one synchronous Core request, not a global concurrent callback.
    """
    token = _commit_fence.set((store, check))
    try:
        yield
    finally:
        _commit_fence.reset(token)


def check_commit_fence(store):
    fence = _commit_fence.get()
    if fence is not None and fence[0] is store:
        fence[1](store.conn)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


@contextmanager
def transaction(store):
    with store._lock:
        store.conn.execute("BEGIN IMMEDIATE")
        try:
            check_commit_fence(store)
            yield store.conn
            check_commit_fence(store)
            store.conn.execute("COMMIT")
        except BaseException:
            store.conn.execute("ROLLBACK")
            raise
