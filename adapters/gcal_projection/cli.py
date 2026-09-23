"""`python -m adapters.gcal_projection`: one reconcile pass of the Google Calendar projection.

Default is a dry run: read the schedule from Core and the state file, print what would
be created, updated or deleted. Nothing is sent to Google.

  --apply          call Google and update the state file
  --adopt KEY ...  take ownership back of events marked as drift (the user said the
                   phone edit can be overwritten); combine with --apply

Environment:
  ASSISTHUB_CORE_SOCKET          Core socket (get_schedule)
  ASSISTHUB_GCAL_CALENDAR_ID     the dedicated calendar (never the primary one by default)
  ASSISTHUB_GCAL_CREDENTIALS     authorized-user JSON (client_id, client_secret, refresh_token)
  ASSISTHUB_GCAL_STATE           mapping/etag/drift state file (no secrets)

Exit: 0 ok (drift and unknown outcomes are reported, and the next pass retries unknown
ones), 1 a write was rejected, 2 configuration or Core problem.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from . import projection
from .google import CalendarClient, GoogleRejected, GoogleUnknown


@contextmanager
def locked_state(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                state = {"version": 1, "events": {}, "drift": {}}
            yield state
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def fetch_wanted(core):
    response = core.tool("get_schedule", {"days": projection.WINDOW_DAYS})
    if response["status"] == "unavailable":
        raise CoreError("get_schedule unavailable: %s" % response.get("error"))
    return projection.desired_events(response["data"] or {})


def main(argv=None, env=None, core=None, client=None, now=None):
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="python -m adapters.gcal_projection")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--adopt", nargs="*", default=[])
    args = parser.parse_args(argv)
    now = now or datetime.now(timezone.utc)

    if core is None:
        if not env.get("ASSISTHUB_CORE_SOCKET"):
            print("ASSISTHUB_CORE_SOCKET is not set", file=sys.stderr)
            return 2
        core = CoreClient(env["ASSISTHUB_CORE_SOCKET"])
    state_path = env.get("ASSISTHUB_GCAL_STATE")
    try:
        wanted = fetch_wanted(core)
    except (CoreUnavailable, CoreError) as exc:
        print("core: %s" % exc, file=sys.stderr)
        return 2

    if not args.apply:
        state = {"events": {}, "drift": {}}
        if state_path and Path(state_path).exists():
            state = json.loads(Path(state_path).read_text(encoding="utf-8"))
        ops = projection.plan_ops(state, wanted, now)
        print(json.dumps({"dry_run": True, "desired": len(wanted),
                          "ops": [{"op": op, "key": key, "summary": wanted.get(key, {}).get("summary")}
                                  for op, key in ops]}, ensure_ascii=False, indent=1))
        return 0

    missing = [k for k in ("ASSISTHUB_GCAL_CALENDAR_ID", "ASSISTHUB_GCAL_CREDENTIALS", "ASSISTHUB_GCAL_STATE")
               if not env.get(k)]
    if missing:
        print("missing settings: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    if client is None:
        try:
            credentials = json.loads(Path(env["ASSISTHUB_GCAL_CREDENTIALS"]).read_text(encoding="utf-8"))
            client = CalendarClient(credentials, env["ASSISTHUB_GCAL_CALENDAR_ID"])
        except (OSError, ValueError) as exc:
            print("credentials: %s" % type(exc).__name__, file=sys.stderr)  # never print the file
            return 2
    try:
        with locked_state(state_path) as state:
            for key in args.adopt:
                state.setdefault("drift", {}).pop(key, None)
                state.setdefault("events", {}).pop(key, None)  # re-create from Core's version
            summary = projection.reconcile(state, wanted, client, now)
    except (GoogleUnknown, GoogleRejected) as exc:  # token refresh failed before any op
        print("google: %s" % exc, file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if summary["rejected"] else 0
