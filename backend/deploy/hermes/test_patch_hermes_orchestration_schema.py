import os
import ast
import sqlite3
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / 'plugins'))
from patch_hermes_orchestration_schema import patch, apply_patch
from mimi_orchestration.schema import migrate

PINNED = Path(os.environ['HERMES_SOURCE']) / 'hermes_state_schema.py' if os.environ.get('HERMES_SOURCE') else None


def test_patch_idempotent_and_unknown_rejected(tmp_path):
    source = 'class SessionSchemaMixin:\n    def _init_schema(self):\n        self._ensure_unique_title_index(cursor)\n'
    first = patch(source)
    assert patch(first) == first
    ast.parse(first)
    with pytest.raises(ValueError):
        patch('unknown')
    (tmp_path / 'hermes_state_schema.py').write_text(source)
    assert apply_patch(tmp_path)
    assert not apply_patch(tmp_path)


def test_pinned_native_lifecycle_calls_migration():
    if PINNED is None or not PINNED.exists():
        pytest.skip('pinned native source not present')
    tree = ast.parse(patch(PINNED.read_text()))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'SessionSchemaMixin')
    method = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_init_schema')
    # Execute the ACTUAL patched native lifecycle method with native subsystems
    # stubbed: verifies placement/connection identity, not full SessionDB boot.
    namespace = {'report_startup_progress': lambda *a, **k: None, 'SCHEMA_SQL': 'CREATE TABLE schema_version(version INTEGER); CREATE TABLE state_meta(key TEXT,value TEXT); CREATE TABLE messages(active INTEGER);',
                 'SCHEMA_VERSION': 30, 'FTS_STALE_KEY': 'fts', 'DEFERRED_INDEX_SQL': '',
                 'contextlib': __import__('contextlib'), 'sqlite3': sqlite3,
                 'datetime': __import__('datetime'), 'uuid': __import__('uuid'), 'logger': __import__('logging').getLogger(__name__)}
    module = ast.Module(body=[method], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(PINNED), 'exec'), namespace)
    class Host:
        def __init__(self):
            self._conn = sqlite3.connect(':memory:')
        def __getattr__(self, name):
            return lambda *a, **k: False
    host = Host()
    namespace['_init_schema'](host)
    assert host._conn.execute("SELECT value FROM mimi_orchestration_meta WHERE key='schema_version'").fetchone()[0] == '1'
    assert host._conn.execute('SELECT version FROM schema_version').fetchone()[0] == 30
