"""Bounded C0/local replay: native implementation + synthetic loopback model only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).parent / 'evidence/U08-a4'
NATIVE = Path(os.environ.get('UI26_NATIVE_SOURCE', str(ROOT.parent / 'I0/.local/i0-attempt6/native-original')))
OUT.mkdir(parents=True, exist_ok=True)
if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
    raise SystemExit('STOP_REQUESTED: no verification started')
if not (NATIVE / 'run_agent.py').is_file():
    raise SystemExit('Provide UI26_NATIVE_SOURCE pointing to pinned native checkout')
with tempfile.TemporaryDirectory(prefix='u08-a4-profile-') as profile:
    # Only synthetic config; no user/provider settings or credentials are read.
    Path(profile, 'config.yaml').write_text(json.dumps({
        'model': {'default': 'synthetic-loopback', 'provider': 'openai-compat'},
        'agent': {'max_turns': 1}, 'compression': {'enabled': False},
        'memory': {'memory_enabled': False}, 'display': {'reasoning': False}}))
    env = {k: os.environ[k] for k in ('PATH', 'TMPDIR', 'LANG', 'LC_ALL', 'SYSTEMROOT') if k in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE='1', HERMES_HOME=profile,
               HERMES_STATE_DIR=profile, PYTHONPATH=str(NATIVE),
               HERMES_TELEMETRY_ENABLED='false', NO_PROXY='127.0.0.1,localhost')
    command = [sys.executable, '-m', 'unittest', 'discover', '-s', '.local/backend/tests/ui26/preferences', '-p', 'test_*.py', '-v']
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, timeout=180)
    core_command = [sys.executable, '-m', 'unittest', 'discover', '-s', '.local/backend/core/tests', '-p', 'test_ui26_preferences.py', '-v']
    core_env = {**env, 'PYTHONPATH': str(ROOT / '.local/backend/core') + os.pathsep + str(NATIVE)}
    core = subprocess.run(core_command, cwd=ROOT, env=core_env, capture_output=True, text=True, timeout=60)
log = OUT / 'focused-final.log'
log.write_text(result.stdout + result.stderr)
(OUT / 'core-final.log').write_text(core.stdout + core.stderr)
receipt = {'core_command': core_command, 'core_exit': core.returncode, 'command': command, 'cwd': str(ROOT), 'exit': result.returncode,
           'result': 'PASS' if result.returncode == 0 and core.returncode == 0 else 'FAIL',
           'native_source': str(NATIVE), 'evidence_level': 'actual pinned native implementation + loopback synthetic model HTTP; actual Core and BiliAPI with isolated protocol fake; no actual model or live Bili action',
           'fixed_inputs': {'lab': '527e72aac947397d0f7ed2f978d91bd41cc9858b', 'backend': 'd84b82efc6b71e23e2ee31a903d1692e731d5bb4',
                            'I0_lab_readonly': '1e9e47f43be13a103df52e544c2fa810c91683f7', 'I0_backend_readonly': '9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146',
                            'native': 'c07501ec411b5364e5b12b7258c25a6a4c758545'},
           'remaining': ['independent Luna High', 'I0 shared source hook integration', 'C0 actual Mimi synthetic analysis with fake Bili effect transport', 'trusted threshold/folder/U07 setup; no real writes authorized']}
(OUT / 'verification.json').write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(receipt, indent=2))
if result.returncode: print(result.stderr[-18000:])
if core.returncode: print(core.stderr[-18000:])
raise SystemExit(result.returncode or core.returncode)
