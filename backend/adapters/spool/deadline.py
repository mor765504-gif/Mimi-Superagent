"""One lease-owning timed drain thread per source, fenced by kernel flock.

A timeout bounds the caller's wait. It cannot cancel an arbitrary callback.
The daemon thread keeps its manager operation and drain descriptor until the
callback and bound receipt handling finish. There is no executor/atexit join.
"""

import math
import threading
import time


def timed_drain(spool, fd, submit, timeout, limit):
    # Ownership of fd is transferred by the caller, even on startup failure.
    try:
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout must be finite and >= 0")
    except BaseException:
        spool.manager.close_fd(fd)
        raise
    condition = threading.Condition()
    cancelled = threading.Event()
    deadline = time.monotonic() + timeout
    released = 0
    ready = False
    done = False
    failure = None

    def invoke(envelope):
        nonlocal deadline
        with condition:
            if cancelled.is_set():
                raise TimeoutError("drain wait expired before next submission")
            deadline = time.monotonic() + timeout
            condition.notify_all()
        return submit(envelope)

    def acknowledge():
        nonlocal released
        with condition:
            released += 1
            spool._last_error = None
            spool._submission_outcome = (
                "late_completion" if cancelled.is_set() else "completed"
            )

    def run():
        nonlocal done, failure, ready
        fd_pending = True
        try:
            # The caller has already admitted the operation. A concurrent
            # stop must still allow this owned work to finish, with a fresh
            # thread-bound root lease rather than transferring its token.
            with spool.manager.operation(_admitted=True):
                with condition:
                    ready = True
                    condition.notify_all()
                try:
                    spool._drain(
                        invoke, limit, cancelled=cancelled, on_release=acknowledge
                    )
                    if cancelled.is_set() and spool._last_error is not None:
                        spool._submission_outcome = "unknown"
                finally:
                    if spool.manager._failure is None:
                        fd_pending = False
                        spool.manager.close_fd(fd)
        except BaseException as exc:
            failure = exc
            if cancelled.is_set():
                spool._submission_outcome = "unknown"
                spool._last_error = str(exc)
        finally:
            if fd_pending and spool.manager._failure is None:
                try:
                    spool.manager.close_fd(fd)
                except BaseException as exc:
                    failure = exc
            with condition:
                done = True
                condition.notify_all()

    try:
        worker = threading.Thread(
            target=run, name="spool-drain-" + spool.source, daemon=True
        )
        worker.start()
    except BaseException:
        spool.manager.close_fd(fd)
        raise
    with condition:
        # Keep caller admission alive until the new thread owns its operation.
        while not ready and not done:
            condition.wait()
        while not done:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                cancelled.set()
                spool._last_error = (
                    "submit timed out after %ss; callback may remain active" % timeout
                )
                spool._submission_outcome = "inflight"
                return released
            condition.wait(remaining)
        if failure is not None:
            raise failure
        return released
