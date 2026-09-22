"""`python -m adapters.usage_bridge --source pg|hermes [--write]`

Copies existing model-usage records into Core's usage ledger through the Core socket
(record_usage, insert-once by attempt_id). Default is a dry run that prints the mapped
records' summary and writes nothing.

  --source pg      legacy PostgreSQL ai_model_usage rows from the last --days days.
                   DSN from the env var named by --dsn-env (never printed). Stateless:
                   re-reading a window is harmless because attempt_ids repeat.
  --source hermes  Hermes state.db (read-only) running totals; records the growth
                   since --state's counters. A key's counters are saved right after
                   Core accepts its record, so a crash mid-run never re-counts growth.
                   Shrunk counters (a recreated row) skip that row and restart from it.

Hermes safety: if --state is missing but Core already holds hermes usage, the run
records a baseline (current counters, nothing written) instead of re-recording totals
that were already counted, and says so.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from . import mapping

HERMES_COLUMNS = ("session_id", "model", "billing_provider", "billing_base_url", "task") + mapping.HERMES_COUNTERS \
    + ("estimated_cost_usd", "last_seen")


def read_pg_rows(dsn, since):
    import psycopg  # lazy: only the pg source needs it
    from psycopg.rows import dict_row
    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True, connect_timeout=10) as conn:
        return conn.execute(
            "SELECT id, route, model, provider_model, provider_response_id, usage, status, created_at "
            "FROM ai_model_usage WHERE created_at >= %s ORDER BY created_at, id", (since,)).fetchall()


def read_hermes_rows(db_path):
    conn = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT %s FROM session_model_usage" % ", ".join(HERMES_COLUMNS))]
    finally:
        conn.close()


def _load_state(path):
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _save_state(path, state):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def core_has_hermes_usage(client):
    response = client.tool("get_ai_cost", {"since": "2000-01-01T00:00:00+00:00",
                                           "until": "2100-01-01T00:00:00+00:00", "group_by": "subsystem"})
    return any((g.get("key") or "").startswith("hermes") and g.get("call_count")
               for g in (response.get("data") or {}).get("groups") or [])


def run_pg(rows, client, write):
    records = [mapping.map_pg_model_usage(r) for r in rows]
    inserted = sum(1 for r in records if client.record_usage(r)) if write else 0
    return {"source": "pg", "rows": len(rows), "inserted": inserted, "written": write}


def run_hermes(rows, client, state_path, write):
    state = _load_state(state_path)
    summary = {"source": "hermes", "rows": len(rows), "written": write}
    if state is None and write and core_has_hermes_usage(client):
        _save_state(state_path, {"counters": {mapping.hermes_key(r): mapping.counters(r) for r in rows}})
        summary.update(baseline=True, inserted=0,
                       note="state missing but Core already has hermes usage: baseline recorded, nothing re-counted")
        return summary
    counters = dict((state or {}).get("counters", {}))
    records, reset = [], []
    for row in rows:
        key = mapping.hermes_key(row)
        try:
            records.append((key, row, mapping.map_hermes_delta(row, counters.get(key))))
        except ValueError:
            # counters shrank (row recreated): nothing trustworthy to add; restart from here
            reset.append(key)
            records.append((key, row, None))
    summary["records"] = sum(1 for _, _, rec in records if rec is not None)
    if reset:
        summary["reset_keys"] = reset
    if not write:
        return summary
    inserted = 0
    for key, row, record in records:
        if record is None:
            continue
        if client.record_usage(record):
            inserted += 1
        # saved after every accepted record: a crash mid-run can never make the next run
        # count the same growth again from older counters
        counters[key] = mapping.counters(row)
        _save_state(state_path, {"counters": counters, "saved_at": datetime.now(timezone.utc).isoformat()})
    for key, row, _ in records:
        counters[key] = mapping.counters(row)
    _save_state(state_path, {"counters": counters, "saved_at": datetime.now(timezone.utc).isoformat()})
    summary["inserted"] = inserted
    return summary


def main(argv=None, env=None, client=None, pg_reader=read_pg_rows, hermes_reader=read_hermes_rows):
    env = os.environ if env is None else env
    p = argparse.ArgumentParser(prog="python -m adapters.usage_bridge")
    p.add_argument("--source", choices=("pg", "hermes"), required=True)
    p.add_argument("--write", action="store_true", help="record into Core (default: dry run)")
    p.add_argument("--days", type=int, default=3, help="pg: look-back window")
    p.add_argument("--dsn-env", default="DATABASE_URL", help="pg: env var holding the DSN")
    p.add_argument("--hermes-db", default="/home/hermes/.hermes/state.db")
    p.add_argument("--state", help="hermes: counters file (required with --write)")
    args = p.parse_args(argv)

    if client is None:
        socket_path = env.get("ASSISTHUB_CORE_SOCKET")
        if not socket_path:
            print("ASSISTHUB_CORE_SOCKET is not set", file=sys.stderr)
            return 2
        client = CoreClient(socket_path)
    try:
        if args.source == "pg":
            dsn = env.get(args.dsn_env)
            if not dsn:
                print("%s is not set" % args.dsn_env, file=sys.stderr)
                return 2
            since = datetime.now(timezone.utc) - timedelta(days=args.days)
            summary = run_pg(pg_reader(dsn, since), client, args.write)
        else:
            if args.write and not args.state:
                print("--state is required with --write for the hermes source", file=sys.stderr)
                return 2
            summary = run_hermes(hermes_reader(args.hermes_db), client, args.state or "", args.write)
    except (CoreUnavailable, CoreError) as exc:
        print("core: %s" % type(exc).__name__, file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 0
