"""Actual finite payload, isolated installed imports/Store; no native/provider."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from deploy.mimi_cli.payload import payload, REGISTERED_CORE_FILES, DISTRIBUTION_FILES


class ProfilesInstalledClosure(unittest.TestCase):
    def test_actual_package_fresh18_upgrade_repackage_and_unknown_refusal(self):
        for name in ('core/assisthub_core/ui26_profiles.py', 'core/assisthub_core/schema_v42.sql'):
            self.assertIn(name, REGISTERED_CORE_FILES)
            self.assertIn(name, DISTRIBUTION_FILES)
        with tempfile.TemporaryDirectory(prefix='c1-installed-') as tmp:
            base = Path(tmp).resolve()
            root = base/'installed'
            files = payload(root, 'synthetic')  # real checkout payload construction
            # Reuse the frozen literal exact-membership expectation without its
            # unrelated Hermes-runtime fixture. Do not skip/patch that fixture.
            repo = Path(__file__).resolve().parents[3]
            tree = ast.parse((repo/'deploy/mimi_cli/tests/test_installed.py').read_text())
            method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                          and n.name == 'test_payload_exact_unpatched_allowlist_and_installed_cli_rerun')
            members = ast.literal_eval(next(n.value for n in method.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == 'app_members' for t in n.targets)))
            expected = {root/'app'/name for name in members}
            expected.update(root/'profiles/synthetic/plugins'/plugin/name
                for plugin, names in (('mimi_memory', ('__init__.py','core_port.py','provider.py','projection.py','plugin.yaml')),
                                      ('school_ingress', ('__init__.py','plugin.yaml')))
                for name in names)
            self.assertEqual(set(files), expected)
            for name in members:
                self.assertEqual(files[root/'app'/name], (repo/name).read_bytes())
            for path, data in files.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            script = r'''
import hashlib, json, sqlite3, sys
from contextlib import closing
from pathlib import Path
app, base = map(Path, sys.argv[1:])
sys.path[:0] = [str(app/'core'), str(app)]
from assisthub_core import contracts, store, ui26_profiles
from deploy.mimi_cli.payload import payload
for module in (contracts, store, ui26_profiles):
    assert Path(module.__file__).resolve().is_relative_to(app), module.__file__
assert contracts.SCHEMA_VERSION == 42
assert [v for v, _ in store.MIGRATIONS] == list(range(1, 43))
assert all(p.resolve().is_relative_to(app) and p.is_file() for _, p in store.MIGRATIONS)
with store.Store(base/'fresh.db', base/'fresh-blobs') as s:
    assert s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == '42'
    svc = ui26_profiles.ProfilesService(s, principal='synthetic', core_profile='default',
        bindings={'mimi':'default'}, config_revision='installed', native_port=object())
    assert svc.reserve('mimi','installed')['state'] == 'pending_native'
    assert svc.bindings()['allowed_sessions'] == []
    columns = {r[1] for r in s.conn.execute('PRAGMA table_info(ui26_profile_routes)')}
    assert {'effective_native_sid','authorization_generation'} <= columns
old, blobs = base/'synthetic18.db', base/'old-blobs'
blobs.mkdir()
data = b'synthetic-installed18-blob\x00\xff'
sha = hashlib.sha256(data).hexdigest()
(blobs/sha).write_bytes(data)
with closing(sqlite3.connect(old)) as c, c:
    for version, sql in store.MIGRATIONS:
        if version <= 18:
            for statement in store._split_sql_statements(sql.read_text()):
                c.execute(statement)
    c.execute("INSERT INTO schema_meta VALUES ('schema_version','18')")
    c.execute("INSERT INTO schema_meta VALUES ('sentinel','preserved')")
    c.execute("INSERT INTO tasks(task_id,title,status,origin,created_at,updated_at) VALUES ('old-task','keep','open','manual','t','t')")
    c.execute("INSERT INTO blobs VALUES (?, 'application/octet-stream', ?, 't')", (sha,len(data)))
    before = tuple(c.execute("SELECT * FROM tasks WHERE task_id='old-task'").fetchone())
with store.Store(old, blobs) as s:
    assert s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0] == '42'
    assert s.conn.execute("SELECT value FROM schema_meta WHERE key='sentinel'").fetchone()[0] == 'preserved'
    assert tuple(s.conn.execute("SELECT * FROM tasks WHERE task_id='old-task'").fetchone()) == before
    assert tuple(s.conn.execute('SELECT * FROM blobs').fetchone()) == (sha,'application/octet-stream',len(data),'t')
    assert (blobs/sha).read_bytes() == data
    assert s.conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert s.conn.execute('PRAGMA foreign_key_check').fetchall() == []
with store.Store(old, blobs) as s:
    assert s.conn.execute('SELECT count(*) FROM ui26_profile_routes').fetchone()[0] == 0
rebuilt = payload(base/'repackage', 'synthetic')
assert (base/'repackage/app/core/assisthub_core/ui26_profiles.py') in rebuilt
assert (base/'repackage/app/core/assisthub_core/schema_v42.sql') in rebuilt
for suffix in ('.py', '.sql'):
    unexpected = app/('core/assisthub_core/unrecognized_profiles_sibling'+suffix)
    unexpected.write_text('# synthetic unknown source')
    try:
        payload(base/'must-refuse', 'synthetic')
    except ValueError as exc:
        assert str(exc) == 'payload_core_source_unrecognized', str(exc)
    else:
        raise AssertionError('unknown Core code must remain rejected')
    finally:
        unexpected.unlink()
print(json.dumps({'scope':'isolated-installed-payload','fresh':42,'upgrade':'18->42',
                  'blob_preserved':True,'unknown_source':'rejected','repackage':'closed'}))
'''
            # -I ignores ambient PYTHONPATH/user site and cwd; only staged roots
            # are explicitly added. All data and working directory are temporary.
            result = subprocess.run([sys.executable, '-I', '-B', '-c', script,
                                     str(root/'app'), str(base)], cwd=base,
                env={'PATH': '/usr/bin:/bin', 'HOME': str(base)},
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertIn('"unknown_source": "rejected"', result.stdout)
            self.assertIn('"upgrade": "18->42"', result.stdout)


if __name__ == '__main__':
    unittest.main()
