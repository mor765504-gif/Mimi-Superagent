"""Verify a C0-only interface proposal; never modifies the worktree registry.

The ordinary Core command still exposes the snoozed-origin failure. This separate
candidate check applies the proposed one-line source patch in a disposable file
and loads that registry module against the same Core dependencies/tests.
"""
import hashlib
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / '.local/backend/core'
sys.path.insert(0, str(CORE))
from assisthub_core.tools import registry

source = CORE / 'assisthub_core/tools/registry.py'
original = source.read_bytes()
proposal = ROOT / '.local/backend/tests/ui26/mimi_today_brief/registry-snoozed-origin-proposal.patch'
with tempfile.TemporaryDirectory() as directory:
    target = Path(directory) / 'core/assisthub_core/tools/registry.py'
    target.parent.mkdir(parents=True)
    target.write_bytes(original)
    applied = subprocess.run(['patch', '-p1', '-d', directory], input=proposal.read_bytes(),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(applied.stdout.decode(), end='')
    if applied.returncode:
        raise SystemExit(applied.returncode)
    print('CANDIDATE ONLY: temporary registry sha256=' + hashlib.sha256(target.read_bytes()).hexdigest())
    spec = importlib.util.spec_from_file_location(registry.__name__, target)
    candidate = importlib.util.module_from_spec(spec)
    sys.modules[registry.__name__] = candidate
    import assisthub_core.tools
    assisthub_core.tools.registry = candidate
    spec.loader.exec_module(candidate)
    suite = unittest.defaultTestLoader.loadTestsFromNames([
        'tests.test_tool_brief', 'tests.test_ui26_mimi_today_brief'])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
assert source.read_bytes() == original, 'Worktree registry must remain untouched'
print('Worktree registry unchanged; candidate results do not mark the worktree PASS.')
raise SystemExit(0 if result.wasSuccessful() else 1)
