# db — AssistHub schema, single source of truth

Before 2026-09-16 the migrations lived in five separate repositories that shared
one database, and the eight oldest tables had no migration file at all. When the
Neon account hit its compute quota and the source became unreadable, the schema
could not be rebuilt from anything checked in. Everything now lives here.

## Layout

    migrations/000_core.sql   reconstructed core tables (see the file header, and ADR-001)
    migrations/001..013       consolidated from ops, intelligence-v2,
                              intelligence-production, ra-registry-import, attendance
    migrate.py                applies them in order, empty database to current
    tests/test_core_schema.py executes real consumer SQL against 000_core.sql

## Applying

    DATABASE_URL=postgresql://assisthub_owner:...@127.0.0.1:5432/assisthub \
        python3 db/migrate.py [--dry-run]

Each file runs in its own transaction and is recorded in `schema_migrations`
with a checksum. Re-running is safe. Editing an already-applied file is refused:
add a new migration instead.

`--dry-run` uses only SELECT statements, including when `schema_migrations` is
absent. An absent ledger means all migration files are pending. Inspection
checks existing checksums without creating the ledger or committing migrations.

`migrate.py` only picks up files matching `NNN_*.sql`, so editor backups and
macOS AppleDouble files cannot be executed by accident.

## 000_core.sql is a reconstruction, not a recovery

Its tables were derived from SQL statements in consumer source code because the
original database could not be read and no backup existed. Every column is
annotated PROVEN or INFERRED. This is authorised by
`docs/program/ADR-001-core-table-reconstruction.md`, which also forbids
describing the result as a recovered schema or the migration as lossless.

Correctness is established by running `tests/test_core_schema.py`, which
executes the real consumer statements, never by reading the DDL.

## Testing

Offline migration-runner contracts use a transactional fake connection.

    python3 -m unittest db.tests.test_migrate_inspection -v

The consumer-schema integration tests below require PostgreSQL.

    DATABASE_URL=... python3 -m unittest discover -s db/tests -v

The tests build a throwaway schema, apply `000_core.sql` into it, and drop it
afterwards. They never touch existing tables.

## Compatibility boundary

Canonical business writes belong to Core's SQLite interfaces. Existing PostgreSQL/API consumers and rollback needs remain supported until explicitly resolved. The ADR-001 reconstruction acceptance applies to its original data-loss scope. Historical cleanup guidance supplies no new migration or data-deletion authorization.
