"""Import the actual finite memory payload outside the source checkout."""
import os
from pathlib import Path
import subprocess
import sys

from deploy.mimi_cli.payload import payload


def test_installed_memory_provider_contains_selector_and_imports(tmp_path):
    import agent.memory_provider as native

    root = tmp_path.resolve() / 'installed'
    compiled = payload(root, 'synthetic')
    source = Path(__file__).resolve().parents[3] / 'deploy/hermes/plugins/mimi_memory/projection.py'
    for target in (root / 'app/deploy/hermes/plugins/mimi_memory/projection.py',
                   root / 'profiles/synthetic/plugins/mimi_memory/projection.py'):
        assert target in compiled
        assert compiled[target] == source.read_bytes()
    for target, data in compiled.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    env = dict(os.environ, PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1',
               PYTHONPATH=os.pathsep.join((str(root / 'app'), str(root / 'app/core'),
                   str(root / 'profiles/synthetic/plugins'), str(Path(native.__file__).resolve().parents[1]))))
    result = subprocess.run([sys.executable, '-c',
        'from agent.memory_provider import MemoryProvider; '
        'from mimi_memory.provider import MimiMemoryProvider; '
        'assert issubclass(MimiMemoryProvider, MemoryProvider)'],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
