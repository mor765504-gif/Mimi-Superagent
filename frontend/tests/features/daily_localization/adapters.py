"""Run unchanged affected adapter suites against this checkout, no old worktrees."""
from pathlib import Path
import importlib.util
import sys
import re
import unittest
ROOT=Path(__file__).resolve().parents[3]
REPO=ROOT.parent
sys.path[:0]=[str(ROOT),str(REPO/'backend'),str(REPO/'backend/core')]
# Old test modules expect ROOT/.local/backend. Adapt only their filesystem root
# to a task-local directory; import targets and test assertions stay unchanged.
stage=REPO/'.local/adapter-paths'
(stage/'.local').mkdir(parents=True,exist_ok=True)
link=stage/'.local/backend'
if link.is_symlink():link.unlink()
for name in ['mimi_tasks','mimi_goals']:
    source=REPO/f'backend/core/assisthub_core/ui26_schema_{name}.sql'
    target=link/f'core/assisthub_core/{source.name}'
    target.parent.mkdir(parents=True,exist_ok=True)
    # Current Store already applies registered schemas; legacy suite reapplies
    # its pending migration. Make only that fixture setup idempotent.
    target.write_text(re.sub(r'CREATE (TABLE|(?:UNIQUE )?INDEX) (?!IF NOT EXISTS)',r'CREATE \1 IF NOT EXISTS ',source.read_text()))
suite=unittest.TestSuite()
for name in ['mimi_tasks','mimi_goals']:
    spec=importlib.util.spec_from_file_location('daily_'+name,ROOT/'tests/features'/name/'test_adapter.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    module.ROOT=stage
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
