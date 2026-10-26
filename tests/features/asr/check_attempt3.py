"""C0/local reproducible checks. No SSH, Git, installation or external sends.

Run with the existing Python runtime that can import pinned Hermes SessionDB.
For a combined candidate set UI26_{U10,U09,I0}_ROOT and UI26_NATIVE_ROOT to the
explicit staged sources. Outputs are append-only per invocation directory.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[3]
BACK = ROOT/'.local/backend'
parser = argparse.ArgumentParser()
parser.add_argument('--python', default=sys.executable)
parser.add_argument('--output', type=Path, required=True)
options = parser.parse_args()
output = options.output.resolve()
output.mkdir(parents=True, exist_ok=False)
environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=os.pathsep.join(map(str, (BACK, BACK/'core'))),
                   UI26_U10_A3_EVIDENCE=str(output))
checks = [
    ('native', ROOT, [options.python, '-m', 'unittest', 'discover', '-s', str(BACK/'tests/ui26/asr'),
                      '-p', 'test_native_authority.py', '-v']),
    ('original-backend', ROOT, [options.python, '-m', 'unittest', 'discover', '-s', str(BACK/'tests/ui26/asr'),
                                '-p', 'test_asr.py', '-v']),
    ('original-core-authorities', BACK, [options.python, '-m', 'unittest', 'core.tests.test_material_authority',
                                        'core.tests.test_processing_authority', '-v']),
    ('actual-u09-u10-mount', ROOT, [options.python, '-m', 'unittest', 'discover', '-s', 'tests/features/asr',
                                  '-p', 'test_*.py', '-v']),
    ('original-frontend', ROOT, ['node', '--test', 'tests/features/asr/asr.test.mjs',
                               'tests/features/asr/recovery.test.mjs', 'tests/features/asr/action_recovery.test.mjs']),
]


def run(check):
    name, cwd, command = check
    started = datetime.now(timezone.utc).isoformat()
    with (output/(name+'.log')).open('w') as log:
        result = subprocess.run(command, cwd=cwd, env=environment, stdout=log, stderr=subprocess.STDOUT)
    return dict(name=name, command=command, cwd=str(cwd), exit=result.returncode,
                started_at=started, finished_at=datetime.now(timezone.utc).isoformat(),
                stdout=str(output/(name+'.log')),
                stdout_sha256=hashlib.sha256((output/(name+'.log')).read_bytes()).hexdigest())


with ThreadPoolExecutor(max_workers=len(checks)) as pool:
    results = list(pool.map(run, checks))
report = dict(platform=platform.platform(), python=options.python,
    supplied_fixed_inputs=dict(lab='71df96dac56b176833204749d85b8cbb0443398c',
                               backend='7ced75dbc25584c3d41663b783f2e7f5fd28d03c'),
    evidence_level='isolated mounted app/native sessions/Core authorities/real MM, fake provider only',
    environment={k: environment[k] for k in ('PYTHONDONTWRITEBYTECODE', 'PYTHONPATH', 'UI26_U10_A3_EVIDENCE')},
    results=results)
(output/'commands.json').write_text(json.dumps(report, indent=2)+'\n')
for result in results:
    print(result['name']+': exit '+str(result['exit'])+'; '+result['stdout'])
sys.exit(0 if all(row['exit'] == 0 for row in results) else 1)
