"""GD-only legacy DB lifecycle adapter; no product or contract redefinition.

The shell owns one pre-created schema. Each legacy DB case gets a transaction
and rollback, including setup errors; its assertions and migrations are intact.
Requires the authorized host's existing psycopg, never a production migrate CLI.
"""
from pathlib import Path
import os
import re
import sys
import types
import unittest


def iter_cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_cases(item)
        else:
            yield item


def bind_database_suite(suite, schema, connect):
    """Bind the known legacy class to one host-generated schema, in memory."""
    if not re.fullmatch(r'attendance_gd_[a-z0-9]+', schema):
        raise ValueError('invalid isolated schema')
    bound = 0
    for case in iter_cases(suite):
        cls = type(case)
        if cls.__module__ != 'test_database' or cls.__name__ != 'PipelineDatabaseTests':
            continue
        migrations = tuple(sys.modules[cls.__module__].MIGRATIONS)

        def setup(self, migrations=migrations):
            self.schema = schema
            self.conn = connect()
            # Registered before any SQL so failed migration/setup also cleans up.
            self.addCleanup(self.conn.close)
            self.addCleanup(self.conn.rollback)
            self.conn.execute('BEGIN')
            self.conn.execute(f'SET LOCAL search_path TO {schema}')
            for migration in migrations:
                self.conn.execute(migration.read_text())

        def teardown(self):
            pass  # addCleanup rolls back, then closes; never drops another schema.

        case.setUp = types.MethodType(setup, case)
        case.tearDown = types.MethodType(teardown, case)
        bound += 1
    return bound


def run_suite(suite, stream=None):
    """Run actual cases; zero cases, errors, failures or any skips fail the gate."""
    stream = stream if stream is not None else sys.stderr
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    if result.testsRun == 0 or result.skipped or not result.wasSuccessful():
        stream.write(f'isolation gate FAIL: run={result.testsRun} '
                     f'fail={len(result.failures)} error={len(result.errors)} '
                     f'skip={len(result.skipped)}\n')
        return 1
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        raise ValueError('usage: isolated_runner.py TEST_CHECKOUT SCHEMA')
    checkout = Path(argv[0]).resolve()
    schema = argv[1]
    if not re.fullmatch(r'attendance_gd_[a-z0-9]+', schema):
        raise ValueError('invalid isolated schema')
    if not (checkout / 'moodle/fixtures/hash_fixture.json').is_file():
        raise ValueError('missing moodle/fixtures/hash_fixture.json')
    service = os.environ.get('PGSERVICE', '')
    if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_-]*', service):
        raise ValueError('explicit test PGSERVICE required')
    os.environ['ATTENDANCE_TEST_DATABASE_URL'] = f'service={service}'
    os.environ['PGOPTIONS'] = f'-c search_path={schema}'
    sys.path.insert(0, str(checkout / 'extractor'))
    sys.path.insert(0, str(checkout / 'extractor/tests'))
    import psycopg
    from psycopg.rows import dict_row

    suite = unittest.defaultTestLoader.discover(str(checkout / 'extractor/tests'))
    bound = bind_database_suite(suite, schema, lambda: psycopg.connect(
        f'service={service}', options=f'-c search_path={schema}',
        row_factory=dict_row, autocommit=True, connect_timeout=15))
    if bound == 0:
        raise ValueError('no legacy database tests bound; isolation gate cannot pass')
    return run_suite(suite)


if __name__ == '__main__':
    sys.exit(main())
