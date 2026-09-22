"""Spool drain daemon core logic.

`python -m adapters.drain` reads the spool root from ``ASSISTHUB_SPOOL_DIR``
and the Core socket path from ``ASSISTHUB_CORE_SOCKET`` -- both already
registered in ``assisthub_core.contracts.CONFIG_KEYS``; this module
introduces no new ``ASSISTHUB_*`` keys (see ``core/tests/test_config_keys.py``,
which fails the build otherwise). It discovers source subdirectories under
the spool root automatically: only names in ``contracts.SOURCES`` are
drained, any other subdirectory is left completely alone and reported with
a warning on stderr.

One pass ("a cycle") is: call Core's ``ping``, then for each known source
(alphabetical order) ``FileSpool(spool_root, source).drain(client.ingest,
limit=batch)`` oldest-first, exactly as ``adapters/spool/spool.py`` already
implements and is not modified here. If ``ping`` raises ``CoreUnavailable``,
or an ``ingest`` call raises ``CoreUnavailable``/``CoreError`` (the op was
accepted by the transport but the server reported BAD_REQUEST/UNKNOWN_OP/
INTERNAL), the *whole cycle* stops immediately: the source in progress keeps
whatever it already released, and every source not yet reached that cycle is
left completely untouched -- one retry owner, no partial fan-out across
sources on a bad cycle. A ``rejected`` receipt is not a stop condition: it is
FileSpool's own dead-letter path and drain continues.

Health file -- ``<spool_root>/drain_status.json``, written atomically
(temp file + ``os.replace``) after every cycle, including on shutdown.
Shape (keep these field names snake_case and stable -- ``get_source_health``
reads this file directly, per the round-2 brief):

    {
      "core_reachable": bool,        # Core answered ping this cycle
      "last_cycle_at": "<iso8601>",  # when this cycle finished
      "sources": {
        "<source>": {
          "queued": int,                    # FileSpool.status()["queued"]
          "dead_letter": int,                # FileSpool.status()["dead_letter"]
          "oldest_age_s": float | null,
          "last_error": str | null,          # FileSpool.status()["last_error"]
          "last_success_at": "<iso8601>" | null
              # last cycle in which this source's drain call completed
              # without CoreUnavailable/CoreError (carried forward from the
              # previous status file otherwise)
        }, ...
      }
    }

Health reporting -- after every cycle in which ``ping`` succeeded (so Core is
known reachable), the daemon calls ``client.report_health(observations)``
with one observation per source drained this cycle (``build_health_observations``,
using the same ``per_source`` dict just written to ``drain_status.json``) plus
one infra observation for the ``"drain"`` component itself (``source`` None,
always healthy, summary = totals across sources). Per-source health is a pure
function of that source's status dict (``compute_source_health``, order
matters, first match wins):

    dead_letter > 0                 -> ("degraded", "dead_letter")
    oldest_age_s > 600              -> ("degraded", "backlog")
    last_error and queued > 0       -> ("degraded", "drain_error")
    otherwise                       -> ("healthy", "ok")

If ``report_health`` itself raises (``CoreUnavailable``/``CoreError``/
anything else), that is logged to stderr and swallowed -- draining already
happened and ``drain_status.json`` is already written; a health-reporting
hiccup must never be treated as a drain failure. When Core is unreachable
this cycle, nothing is reported at all (there is nothing to phone home to);
that absence is visible downstream because the last report goes stale, not
because this module raises.

Retry/backoff: one attempt counter for the whole daemon (not per source).
Any cycle that stops early increments it and sleeps
``backoff.compute_backoff(attempt, cap=backoff_cap)`` (full jitter, 1s ->
``backoff_cap``) before the next cycle; a cycle that runs to completion
resets the counter to 0 and the next sleep is the plain ``--poll-interval``.

Locking: exactly one drainer per spool root. ``acquire_lock`` takes a
non-blocking flock on ``<spool_root>/.drain.lock``; a second process finds
it already held and gets ``DrainLockHeld`` (the CLI turns that into a
non-zero exit without touching any spool file).

Shutdown: SIGTERM/SIGINT (wired in ``cli.py``) set an in-process
``threading.Event``; the daemon finishes the source drain call it is
currently running (``FileSpool.drain`` has no interruption points of its
own and this task does not add any), checks the event between sources and
between cycles, writes one final status file, and exits 0. ``--once`` runs
exactly one cycle and exits: 0 if the cycle ran to completion (drained
everything reachable, or there was nothing to do), 2 if it stopped early
because Core was unreachable or errored.
"""
import fcntl
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from adapters.spool.spool import FileSpool

from .backoff import compute_backoff

STATUS_FILENAME = "drain_status.json"
LOCK_FILENAME = ".drain.lock"

DEFAULT_POLL_INTERVAL = 5.0
DEFAULT_BATCH_LIMIT = 50
DEFAULT_BACKOFF_BASE = 1.0
DEFAULT_BACKOFF_CAP = 60.0
_SLEEP_STEP = 0.05


class DrainLockHeld(Exception):
    """Another drainer already holds the lock for this spool root."""


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def discover_sources(spool_root):
    """Sorted list of subdirectory names under ``spool_root`` that are
    registered sources (``assisthub_core.contracts.SOURCES``). Any other
    subdirectory is skipped with a warning on stderr and never touched."""
    root = Path(spool_root)
    found = []
    if not root.exists():
        return found
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name in contracts.SOURCES:
            found.append(entry.name)
        else:
            print("drain: ignoring unknown source directory %r under %s" % (entry.name, root),
                  file=sys.stderr)
    return found


def acquire_lock(spool_root):
    """Non-blocking flock on ``<spool_root>/.drain.lock``.

    Returns an open file object the caller must keep referenced for the
    process lifetime (the lock releases when it is closed or the process
    exits). Raises ``DrainLockHeld`` if another drainer already holds it.
    """
    root = Path(spool_root)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = root / LOCK_FILENAME
    fh = open(lock_path, "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        fh.close()
        raise DrainLockHeld(str(lock_path)) from exc
    return fh


def _load_previous_status(spool_root):
    path = Path(spool_root) / STATUS_FILENAME
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def write_status(spool_root, core_reachable, per_source, last_cycle_at=None):
    """Atomically write drain_status.json (temp file + os.replace)."""
    root = Path(spool_root)
    root.mkdir(parents=True, exist_ok=True)
    payload = {
        "core_reachable": core_reachable,
        "last_cycle_at": last_cycle_at or _now_iso(),
        "sources": per_source,
    }
    tmp_path = root / ("%s.tmp-%d" % (STATUS_FILENAME, os.getpid()))
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(str(tmp_path), str(root / STATUS_FILENAME))
    return payload


def run_cycle(spool_root, client, sources, batch_limit, stop_event=None):
    """One pass over ``sources``.

    Returns ``(core_reachable, stopped, per_source)`` where ``stopped``
    means the cycle ended early because of CoreUnavailable/CoreError (any
    source after the failing one was left completely untouched).
    """
    previous = _load_previous_status(spool_root).get("sources", {})
    per_source = {}

    try:
        client.ping()
        core_reachable = True
    except (CoreUnavailable, CoreError):
        core_reachable = False

    stopped = not core_reachable
    for name in sources:
        spool = FileSpool(spool_root, name)
        succeeded = False
        attempt_this_source = core_reachable and not stopped and not (stop_event and stop_event.is_set())
        if attempt_this_source:
            failure = {}

            def submit(envelope, _client=client, _failure=failure):
                try:
                    return _client.ingest(envelope)
                except (CoreUnavailable, CoreError) as exc:
                    _failure["error"] = str(exc)
                    raise

            spool.drain(submit, limit=batch_limit)
            if "error" in failure:
                stopped = True
            else:
                succeeded = True

        st = spool.status()
        prev_entry = previous.get(name, {})
        per_source[name] = {
            "queued": st["queued"],
            "dead_letter": st["dead_letter"],
            "oldest_age_s": st["oldest_age_s"],
            "last_error": st["last_error"],
            "last_success_at": _now_iso() if succeeded else prev_entry.get("last_success_at"),
        }
    return core_reachable, stopped, per_source


def _interruptible_sleep(seconds, stop_event, step=_SLEEP_STEP):
    if seconds is None or seconds <= 0:
        return
    deadline = time.monotonic() + seconds
    while True:
        if stop_event is not None and stop_event.is_set():
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(step, remaining))


def compute_source_health(status):
    """Pure per-source health rule; see module docstring. ``status`` is a
    ``FileSpool.status()``-shaped dict (or the equivalent ``per_source[name]``
    entry). Returns ``(health, reason_code)``."""
    if status.get("dead_letter", 0) > 0:
        return "degraded", "dead_letter"
    oldest_age_s = status.get("oldest_age_s")
    if oldest_age_s is not None and oldest_age_s > 600:
        return "degraded", "backlog"
    if status.get("last_error") and status.get("queued", 0) > 0:
        return "degraded", "drain_error"
    return "healthy", "ok"


def build_health_observations(per_source, observed_at):
    """One ``contracts`` health observation per source in ``per_source`` plus
    a summary ``"drain"`` infra observation (source None, always healthy).
    ``per_source`` is the dict ``run_cycle`` returns/``write_status`` writes."""
    observations = []
    total_queued = 0
    total_dead_letter = 0
    for source in sorted(per_source):
        st = per_source[source]
        health, reason_code = compute_source_health(st)
        total_queued += st.get("queued", 0)
        total_dead_letter += st.get("dead_letter", 0)
        observations.append({
            "component_id": "spool:%s" % source,
            "source": source,
            "health": health,
            "reason_code": reason_code,
            "summary": "queued=%s dead_letter=%s oldest_age_s=%s last_error=%s" % (
                st.get("queued"), st.get("dead_letter"), st.get("oldest_age_s"), st.get("last_error")),
            "observed_at": observed_at,
        })
    observations.append({
        "component_id": "drain",
        "source": None,
        "health": "healthy",
        "reason_code": "ok",
        "summary": "sources=%d queued=%d dead_letter=%d" % (
            len(per_source), total_queued, total_dead_letter),
        "observed_at": observed_at,
    })
    return [contracts.validate_health_observation(o) for o in observations]


def report_health(client, per_source, observed_at):
    """Best-effort: build observations and report them; log and swallow any
    failure so a health-reporting problem never breaks draining."""
    try:
        observations = build_health_observations(per_source, observed_at)
        client.report_health(observations)
    except Exception as exc:  # noqa: BLE001 - deliberately broad, see module docstring
        print("drain: report_health failed (%s); continuing" % exc, file=sys.stderr)


def run_daemon(spool_root, core_socket, poll_interval=DEFAULT_POLL_INTERVAL,
               batch_limit=DEFAULT_BATCH_LIMIT, backoff_base=DEFAULT_BACKOFF_BASE,
               backoff_cap=DEFAULT_BACKOFF_CAP, once=False, stop_event=None, rng=None,
               client=None):
    """Run the drain loop; used directly by tests (no argparse/env layer).

    Returns a process exit code: 0 if the last cycle ran to completion (or
    shutdown was requested), 2 if it stopped early on a Core problem. Never
    raises for Core-reachability problems -- only lock contention
    (``DrainLockHeld``) is the caller's concern, handled in ``cli.py``.
    """
    stop_event = stop_event if stop_event is not None else threading.Event()
    client = client or CoreClient(core_socket)
    attempt = 0
    while True:
        sources = discover_sources(spool_root)
        core_reachable, stopped, per_source = run_cycle(spool_root, client, sources, batch_limit,
                                                          stop_event=stop_event)
        status_payload = write_status(spool_root, core_reachable, per_source)
        if core_reachable:
            report_health(client, per_source, status_payload["last_cycle_at"])
        exit_code = 2 if stopped else 0

        if once:
            return exit_code
        if stop_event.is_set():
            return 0

        if stopped:
            delay = compute_backoff(attempt, base=backoff_base, cap=backoff_cap, rng=rng)
            attempt += 1
        else:
            attempt = 0
            delay = poll_interval

        _interruptible_sleep(delay, stop_event)
        if stop_event.is_set():
            return 0
