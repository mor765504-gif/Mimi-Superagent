"""`python -m adapters.ops_bridge --once`: read legacy ops probe rows, map
them to contracts health observations (`mapping.map_rows`), report them to
Core over the frozen socket protocol (`core_protocol.CoreClient.report_health`).

Reads ``ASSISTHUB_CORE_SOCKET`` from the environment (already a registered
key in ``assisthub_core.contracts.CONFIG_KEYS``; no new ``ASSISTHUB_*`` key
is introduced here). The Postgres DSN is *not* an ``ASSISTHUB_*`` key: it is
taken from the environment variable named by ``--dsn-env`` (default
``DATABASE_URL``, matching ``ops/assisthub_ops``'s own convention) and is
never logged -- only the variable *name* ever appears in output.

The row reader is always injectable (``run_once(row_reader, client)`` and
``main(argv, row_reader=..., client=...)``) so tests never need a real
Postgres connection; production wires ``build_default_row_reader`` which
lazily imports ``assisthub_ops.store`` (see its docstring for why this is
lazy and where it expects that package to be importable from).
"""
import argparse
import json
import os
import sys

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable

from . import mapping


def run_once(row_reader, client):
    """``row_reader()`` -> list of dict-like rows (``ops_health`` view
    shape). Maps them, reports whatever mapped cleanly, and returns a plain
    summary dict. Raises ``CoreUnavailable``/``CoreError`` straight through
    -- the caller (``main``) turns that into exit code 2; there is nothing
    sensible to report if Core cannot be reached at all."""
    rows = list(row_reader())
    observations, skipped = mapping.map_rows(rows)
    updated = client.report_health(observations) if observations else 0
    return {
        "rows": len(rows),
        "mapped": len(observations),
        "skipped_missing_observed_at": skipped,
        "updated": updated,
    }


def _read_ops_health_rows(dsn):
    """Production row reader body. Lazily imports psycopg and
    ``assisthub_ops.store`` so this module (and its tests) never require
    either to be installed/importable. ``assisthub_ops`` lives under the
    sibling ``ops/`` directory in this repo's layout (not on ``sys.path`` by
    default the way ``assisthub_core`` is) -- add it if it is not already
    importable, then defer entirely to ``PgStore.health_view()``. ``dsn`` is
    a connection string; it is passed to psycopg and never printed/logged."""
    try:
        import assisthub_ops.store  # noqa: F401
    except ImportError:
        from pathlib import Path
        ops_dir = Path(__file__).resolve().parents[2] / "ops"
        if str(ops_dir) not in sys.path:
            sys.path.insert(0, str(ops_dir))
        import assisthub_ops.store  # noqa: F401

    import psycopg
    from psycopg.rows import dict_row
    from assisthub_ops.store import PgStore

    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True, connect_timeout=10) as conn:
        return PgStore(conn).health_view()


def build_default_row_reader(dsn_env):
    def _reader():
        dsn = os.environ.get(dsn_env)
        if not dsn:
            raise RuntimeError("environment variable %s is not set" % dsn_env)
        return _read_ops_health_rows(dsn)
    return _reader


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m adapters.ops_bridge",
        description="Map legacy ops probe health rows to Core report_health observations.")
    parser.add_argument("--once", action="store_true",
                        help="run one mapping+report pass then exit (the only mode; a systemd "
                             ".timer supplies periodicity, see deploy/systemd/)")
    parser.add_argument("--dsn-env", default="DATABASE_URL",
                        help="environment variable holding the Postgres DSN (default: %(default)s); "
                             "its value is never logged")
    return parser


def main(argv=None, row_reader=None, client=None):
    args = build_parser().parse_args(argv)

    core_socket = os.environ.get("ASSISTHUB_CORE_SOCKET")
    if not core_socket:
        print("ops_bridge: ASSISTHUB_CORE_SOCKET must be set", file=sys.stderr)
        return 1

    if row_reader is None:
        row_reader = build_default_row_reader(args.dsn_env)
    if client is None:
        client = CoreClient(core_socket)

    try:
        result = run_once(row_reader, client)
    except (CoreUnavailable, CoreError) as exc:
        print("ops_bridge: core unreachable (%s)" % exc, file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print("ops_bridge: %s" % exc, file=sys.stderr)
        return 1

    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
