"""`python -m adapters.usage_bridge --source pg|hermes [--write]`

Copies existing model-usage records into Core's usage ledger through the Core socket
(record_usage, insert-once by attempt_id). Default is a dry run that prints the mapped
records' summary and writes nothing.

  --source pg      legacy PostgreSQL ai_model_usage rows from the last --days days.
                   DSN from the env var named by --dsn-env (never printed). Stateless:
                   re-reading a window is harmless because attempt_ids repeat.
  --source hermes  Hermes state.db files (read-only) running totals; records the growth
                   since --state's counters, per source (see hermes.py for the source
                   descriptor, the v2 state file and the pending-interval protocol).
                   --hermes-db [LABEL=]PATH, repeatable; a bare PATH or no flag is the
                   legacy ``default`` source (/home/hermes/.hermes/state.db). Paths that
                   reach the same file are aliases of one source and are read once.
                   --first-run LABEL=baseline|import decides a source's first run; only
                   ``default`` has an automatic rule (today's baseline rule).
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from . import hermes, mapping

DEFAULT_HERMES_DB = "/home/hermes/.hermes/state.db"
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


def run_pg(rows, client, write):
    records = [mapping.map_pg_model_usage(r) for r in rows]
    inserted = sum(1 for r in records if client.record_usage(r)) if write else 0
    return {"source": "pg", "rows": len(rows), "inserted": inserted, "written": write}


def run_hermes(sources, client, state_path, write, first_run=None):
    return hermes.run(sources, client, state_path, write, first_run)


LABEL_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_-")


def _labelled(text):
    """'LABEL=VALUE' -> (LABEL, VALUE); anything else belongs to the default source."""
    label, sep, value = text.partition("=")
    if sep and label and set(label) <= LABEL_CHARS:
        return label, value
    return hermes.DEFAULT_SOURCE, text


def main(argv=None, env=None, client=None, pg_reader=read_pg_rows, hermes_reader=read_hermes_rows,
         identity=hermes.db_identity, *, binding_ref=None):
    # Only trusted host assembly supplies binding_ref; Core rechecks it per call.
    env = os.environ if env is None else env
    p = argparse.ArgumentParser(prog="python -m adapters.usage_bridge")
    p.add_argument("--source", choices=("pg", "hermes"), required=True)
    p.add_argument("--write", action="store_true", help="record into Core (default: dry run)")
    p.add_argument("--days", type=int, default=3, help="pg: look-back window")
    p.add_argument("--dsn-env", default="DATABASE_URL", help="pg: env var holding the DSN")
    p.add_argument("--hermes-db", action="append", default=[], metavar="[LABEL=]PATH",
                   help="hermes: a state.db, repeatable (bare PATH = the default source)")
    p.add_argument("--first-run", action="append", default=[], metavar="[LABEL=]baseline|import",
                   help="hermes: how a source with no saved counters starts")
    p.add_argument("--state", help="hermes: counters file (required with --write)")
    args = p.parse_args(argv)

    if client is None:
        socket_path = env.get("ASSISTHUB_CORE_SOCKET")
        if not socket_path:
            print("ASSISTHUB_CORE_SOCKET is not set", file=sys.stderr)
            return 2
        client = CoreClient(socket_path, binding_ref=binding_ref)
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
            configured = [_labelled(v) for v in args.hermes_db] or [(hermes.DEFAULT_SOURCE, DEFAULT_HERMES_DB)]
            first_run = dict(_labelled(v) for v in args.first_run)
            labels = [label for label, _ in configured]
            bad = sorted({l for l in labels if labels.count(l) > 1}) + sorted(
                "%s=%s" % kv for kv in first_run.items() if kv[1] not in hermes.FIRST_RUN_MODES)
            if bad:
                print("bad --hermes-db/--first-run: %s" % ", ".join(bad), file=sys.stderr)
                return 2
            sources, errors = hermes.resolve_sources(configured, identity)
            for src in sources:
                src["rows"] = hermes_reader(src["paths"][0])
            summary = run_hermes(sources, client, args.state or "", args.write, first_run)
            if errors:
                summary["source_errors"] = errors
            if errors or any("skipped" in s for s in summary["sources"]):
                print(json.dumps(summary, ensure_ascii=False))
                return 1
    except (CoreUnavailable, CoreError) as exc:
        print("core: %s" % type(exc).__name__, file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 0
