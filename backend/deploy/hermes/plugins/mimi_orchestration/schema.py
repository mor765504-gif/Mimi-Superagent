"""Additive extension of Hermes state.db, called by its native schema lifecycle.

No connection creation, commits, or changes to the upstream schema_version.
JSON preserves versioned contract payloads; immutable facts have stable primary keys.
"""
TABLES = ('tasks', 'attempts', 'inputs', 'deliveries', 'events', 'results', 'actions', 'decisions')


def migrate(connection):
    connection.execute('SAVEPOINT mimi_orchestration_schema')
    try:
        connection.execute('CREATE TABLE IF NOT EXISTS mimi_orchestration_meta '
                           '(key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        row = connection.execute("SELECT value FROM mimi_orchestration_meta WHERE key='schema_version'").fetchone()
        if row and int(row[0]) > 1:
            raise RuntimeError('unsupported mimi orchestration schema')
        for table in TABLES:
            connection.execute(f'CREATE TABLE IF NOT EXISTS mimi_orchestration_{table} '
                               '(id TEXT PRIMARY KEY, data TEXT NOT NULL)')
        # I owns trusted source/session locators for cold gateway reconstruction.
        # No credentials, config blobs, executable text or agent objects.
        connection.execute('CREATE TABLE IF NOT EXISTS mimi_gateway_scopes '
                           '(scope_key TEXT PRIMARY KEY, metadata TEXT NOT NULL)')
        # B owns these native tables; install through the SAME host migration.
        from importlib.util import find_spec
        if find_spec(__package__ + '.native_executor') is not None:
            from .native_executor import migration_sql
            for statement in migration_sql():
                connection.execute(statement)
        connection.execute("INSERT OR IGNORE INTO mimi_orchestration_meta VALUES ('schema_version','1')")
        connection.execute("INSERT OR IGNORE INTO mimi_orchestration_meta VALUES ('writer_epoch','0')")
        connection.execute("INSERT OR IGNORE INTO mimi_orchestration_meta VALUES ('work_version','0')")
        connection.execute('RELEASE mimi_orchestration_schema')
    except BaseException:
        connection.execute('ROLLBACK TO mimi_orchestration_schema')
        connection.execute('RELEASE mimi_orchestration_schema')
        raise
