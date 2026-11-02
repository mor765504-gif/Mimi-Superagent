"""C0 reproduction for a4; existing runtime, isolated sockets, no remote I/O.

No Git/SSH/install/provider credentials. Set UI26_{U10,U09,I0}_ROOT and
UI26_NATIVE_ROOT to explicit staged roots for final candidate reproduction.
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
parser.add_argument('--output', required=True, type=Path)
options = parser.parse_args()
output = options.output.resolve()
output.mkdir(parents=True, exist_ok=False)
i0 = Path(os.environ.get('UI26_I0_ROOT', ROOT.parent/'I0'))
u09 = Path(os.environ.get('UI26_U09_ROOT', ROOT.parent/'U09'))
paths = [BACK/p for p in (
    'adapters/secretary_school/turn_auth.py', 'deploy/mimi_cli/ui26_asr_authority.py',
    'core/assisthub_core/material_authority.py', 'core/assisthub_core/ui26_material_authority.py',
    'core/assisthub_core/processing_authority.py', 'adapters/multimodal/ui26_asr.py',
    'tests/ui26/asr/test_native_authority.py', 'tests/ui26/asr/test_native_scopes.py')]
paths += [ROOT/'server/features/asr/feature.py', i0/'.local/backend/deploy/mimi_cli/ui26_host.py',
          u09/'server/features/attachments/feature.py', u09/'server/shared/materials.py',
          u09/'.local/backend/adapters/multimodal/ui26_materials.py']

def hashes():
    return {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}

before = hashes()
environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                   PYTHONPATH=os.pathsep.join(map(str, (BACK, BACK/'core'))))
environment['UI26_I0_HOST_SHA256'] = os.environ.get('UI26_I0_HOST_SHA256',
    before[str((i0/'.local/backend/deploy/mimi_cli/ui26_host.py').resolve())])
checks = [
    ('native-scopes', ROOT, [options.python, '-m', 'unittest', 'discover', '-s', str(BACK/'tests/ui26/asr'),
                           '-p', 'test_native_scopes.py', '-v']),
    ('original-native-a3', ROOT, [options.python, '-m', 'unittest', 'discover', '-s', str(BACK/'tests/ui26/asr'),
                                 '-p', 'test_native_authority.py', '-v']),
    ('original-asr', ROOT, [options.python, '-m', 'unittest', 'discover', '-s', str(BACK/'tests/ui26/asr'),
                           '-p', 'test_asr.py', '-v']),
    ('original-core-authorities', BACK, [options.python, '-m', 'unittest', 'core.tests.test_material_authority',
                                        'core.tests.test_processing_authority', '-v']),
    ('legacy-school', BACK, [options.python, '-m', 'unittest',
        'adapters.secretary_school.tests.test_processing_bridge',
        'adapters.secretary_school.tests.test_native_authority_assembly.NativeAssemblyTests.test_exact_old_turn_nonce_no_replay_and_expiry', '-v']),
]

def run(check):
    name, cwd, command = check
    evidence = output/name
    evidence.mkdir()
    env = dict(environment, UI26_U10_A3_EVIDENCE=str(evidence), UI26_U10_A4_EVIDENCE=str(evidence))
    started = datetime.now(timezone.utc).isoformat()
    with (output/(name+'.log')).open('w') as log:
        result = subprocess.run(command, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT)
    return dict(name=name, command=command, cwd=str(cwd), exit=result.returncode, started_at=started,
                finished_at=datetime.now(timezone.utc).isoformat(), stdout=str(output/(name+'.log')),
                stdout_sha256=hashlib.sha256((output/(name+'.log')).read_bytes()).hexdigest())

with ThreadPoolExecutor(max_workers=len(checks)) as pool:
    results = list(pool.map(run, checks))
after = hashes()
unchanged = before == after
report = dict(platform=platform.platform(), python=options.python,
    supplied_fixed_inputs=dict(lab='2e704aa245d23d25c54804867b82530e01e5c188',
                               backend='0e37b7b9b7e244f05446a0d788fca940a1579ee1'),
    evidence_level='isolated mounted app/native sessions/Core verification/real MM; provider fake only',
    environment={k: environment[k] for k in ('PYTHONDONTWRITEBYTECODE', 'PYTHONPATH', 'UI26_I0_HOST_SHA256')},
    source_before=before, source_after=after, inputs_unchanged=unchanged, results=results)
(output/'commands.json').write_text(json.dumps(report, indent=2)+'\n')
for result in results: print(result['name']+': exit '+str(result['exit'])+'; '+result['stdout'])
print('fixed source bytes unchanged:', unchanged)
sys.exit(0 if unchanged and all(row['exit'] == 0 for row in results) else 1)
