"""Apply db/migrations/*.sql in order. One command, empty database to current.

The single source of truth for the AssistHub schema. Before 2026-09-16 the
migrations lived in five separate repositories that shared one database, and the
six oldest tables had no migration at all — which is why the schema could not be
rebuilt when the source became unreadable. Everything now lives here.

Usage:
    DATABASE_URL=postgresql://assisthub_owner:...@127.0.0.1:5432/assisthub \
        python3 db/migrate.py [--dry-run]

Each file runs inside its own transaction: a failure rolls that file back and
stops, leaving earlier files applied. Applied files are recorded in
schema_migrations and skipped on later runs, so re-running is safe.
"""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

MIGRATIONS = Path(__file__).resolve().parent / 'migrations'

LEDGER = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  filename    text PRIMARY KEY,
  checksum    text NOT NULL,
  applied_at  timestamptz NOT NULL DEFAULT now()
)
"""


def connect(url):
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(url, row_factory=dict_row, autocommit=True, connect_timeout=10)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    dry_run = '--dry-run' in argv

    url = os.environ.get('DATABASE_URL')
    if not url:
        print('DATABASE_URL is not set', file=sys.stderr)
        return 2

    # Numbered prefix only: ignores editor backups and macOS AppleDouble ._ files
    files = sorted(MIGRATIONS.glob('[0-9][0-9][0-9]_*.sql'))
    if not files:
        print(f'no migrations found in {MIGRATIONS}', file=sys.stderr)
        return 2

    with connect(url) as conn:
        if dry_run:
            ledger_exists = conn.execute("SELECT to_regclass('schema_migrations') AS ledger").fetchone()['ledger']
        else:
            conn.execute(LEDGER)
            ledger_exists = True
        applied = ({r['filename']: r['checksum']
                    for r in conn.execute('SELECT filename, checksum FROM schema_migrations').fetchall()}
                   if ledger_exists else {})

        pending, changed = [], []
        for f in files:
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            if f.name not in applied:
                pending.append((f, digest))
            elif applied[f.name] != digest:
                changed.append(f.name)

        if changed:
            # An already-applied file that has since been edited is a mistake, not
            # something to silently re-run: the database no longer matches the file.
            print('ERROR: these applied migrations have been modified since they ran:', file=sys.stderr)
            for name in changed:
                print(f'  {name}', file=sys.stderr)
            print('Add a new migration instead of editing an applied one.', file=sys.stderr)
            return 1

        if not pending:
            print(f'up to date ({len(applied)} migrations applied)')
            return 0

        if dry_run:
            print(f'would apply {len(pending)} migration(s):')
            for f, _ in pending:
                print(f'  {f.name}')
            return 0

        for f, digest in pending:
            try:
                with conn.transaction():
                    conn.execute('SET LOCAL search_path TO public')
                    conn.execute(f.read_text())
                    conn.execute(
                        'INSERT INTO schema_migrations(filename, checksum) VALUES (%s, %s)',
                        (f.name, digest))
            except Exception as exc:  # noqa: BLE001 - report which file, then stop
                print(f'FAILED {f.name}: {type(exc).__name__}: {exc}', file=sys.stderr)
                return 1
            print(f'applied {f.name}')

        print(f'done ({len(pending)} applied, {len(applied) + len(pending)} total)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
