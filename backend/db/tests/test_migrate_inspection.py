"""Migration runner contract with a transactional fake DB. No PostgreSQL connection."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from db import migrate


class Result:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0]


class FakeConnection:
    def __init__(self, applied=None, fail=None, read_only=False):
        self.applied = applied
        self.fail = fail
        self.read_only = read_only
        self.statements = []
        self.effects = []
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def execute(self, sql, params=None):
        self.statements.append((sql.strip(), params))
        if self.read_only and not sql.strip().startswith('SELECT'):
            raise AssertionError('write attempted on inspection connection')
        if 'to_regclass' in sql:
            return Result([{'ledger': 'schema_migrations' if self.applied is not None else None}])
        if sql == migrate.LEDGER:
            if self.applied is None:
                self.applied = {}
        elif sql.startswith('SELECT filename'):
            if self.applied is None:
                raise AssertionError('read of absent ledger')
            return Result([{'filename': name, 'checksum': checksum} for name, checksum in self.applied.items()])
        elif sql.startswith('INSERT INTO schema_migrations'):
            if self.fail == 'ledger insert':
                raise RuntimeError('fixture ledger failure')
            self.applied[params[0]] = params[1]
        elif sql.startswith('CREATE FIXTURE'):
            self.effects.append(sql)
            if sql == self.fail:
                raise RuntimeError('fixture migration failure')
        return Result([])

    @contextlib.contextmanager
    def transaction(self):
        before = (dict(self.applied), list(self.effects))
        try:
            yield
        except Exception:
            self.applied, self.effects = before
            self.rollbacks += 1
            raise
        else:
            self.commits += 1


class MigrationInspectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.files = {'000_first.sql': 'CREATE FIXTURE first', '001_second.sql': 'CREATE FIXTURE second'}
        for name, text in self.files.items():
            (self.directory / name).write_text(text)
        (self.directory / '._002_ignored.sql').write_text('ignored')
        (self.directory / '002_ignored.sql.bak').write_text('ignored')

    def checksum(self, name):
        return hashlib.sha256((self.directory / name).read_bytes()).hexdigest()

    def run_main(self, conn, args):
        with patch.dict(os.environ, {'DATABASE_URL': 'fixture-only'}), \
                patch.object(migrate, 'connect', return_value=conn), \
                patch.object(migrate, 'MIGRATIONS', self.directory), \
                contextlib.redirect_stdout(io.StringIO()) as output, \
                contextlib.redirect_stderr(io.StringIO()) as error:
            code = migrate.main(args)
        return code, output.getvalue(), error.getvalue()

    def test_absent_ledger_dry_run_only_selects(self):
        conn = FakeConnection(read_only=True)
        code, output, _ = self.run_main(conn, ['--dry-run'])
        self.assertEqual(code, 0)
        self.assertIn('would apply 2 migration(s)', output)
        self.assertIsNone(conn.applied)
        self.assertEqual(conn.commits, 0)
        self.assertTrue(all(sql.startswith('SELECT') for sql, _ in conn.statements))

    def test_present_ledger_dry_run_checks_checksums(self):
        conn = FakeConnection({'000_first.sql': self.checksum('000_first.sql')}, read_only=True)
        code, output, _ = self.run_main(conn, ['--dry-run'])
        self.assertEqual(code, 0)
        self.assertIn('would apply 1 migration(s)', output)
        self.assertEqual(conn.commits, 0)

    def test_changed_migration_rejected_in_both_modes(self):
        for args in ([], ['--dry-run']):
            with self.subTest(args=args):
                conn = FakeConnection({'000_first.sql': 'wrong'}, read_only=bool(args))
                code, _, error = self.run_main(conn, args)
                self.assertEqual(code, 1)
                self.assertIn('000_first.sql', error)
                self.assertEqual(conn.commits, 0)
                self.assertEqual(conn.effects, [])

    def test_up_to_date_dry_run_is_read_only(self):
        conn = FakeConnection({name: self.checksum(name) for name in self.files}, read_only=True)
        code, output, _ = self.run_main(conn, ['--dry-run'])
        self.assertEqual(code, 0)
        self.assertIn('up to date (2 migrations applied)', output)
        self.assertEqual(conn.commits, 0)

    def test_apply_is_atomic_per_file_and_rerun_skips_applied(self):
        conn = FakeConnection(fail='CREATE FIXTURE second')
        code, _, _ = self.run_main(conn, [])
        self.assertEqual(code, 1)
        self.assertEqual(conn.applied, {'000_first.sql': self.checksum('000_first.sql')})
        self.assertEqual(conn.effects, ['CREATE FIXTURE first'])
        self.assertEqual((conn.commits, conn.rollbacks), (1, 1))
        conn.fail = None
        self.assertEqual(self.run_main(conn, [])[0], 0)
        self.assertEqual(conn.effects, list(self.files.values()))
        self.assertEqual(conn.commits, 2)
        self.assertEqual(self.run_main(conn, [])[0], 0)
        self.assertEqual(conn.commits, 2)

    def test_ledger_insert_failure_rolls_back_migration_effect(self):
        conn = FakeConnection(fail='ledger insert')
        self.assertEqual(self.run_main(conn, [])[0], 1)
        self.assertEqual(conn.applied, {})
        self.assertEqual(conn.effects, [])
        self.assertEqual((conn.commits, conn.rollbacks), (0, 1))
