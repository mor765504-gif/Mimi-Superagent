"""Run only the owner Core file, retaining actual command, exit and raw output."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

evidence = Path(__file__).resolve().parent
name, backend, ui = sys.argv[1:]
backend = Path(backend).resolve()
command = [sys.executable, '-m', 'unittest', 'discover', '-s', 'core/tests',
           '-p', 'test_ui26_routines_guard.py', '-v']
env_delta = {'PYTHONPATH': str(backend / 'core'), 'UI26_LAB_ROOT': str(Path(ui).resolve()),
             'PYTHONDONTWRITEBYTECODE': '1'}
stop = Path.home() / '.control-plane/failover/STOP_REQUESTED'
if stop.exists():
    raise SystemExit('STOP_REQUESTED: no test started')
result = subprocess.run(command, cwd=backend, env={**os.environ, **env_delta},
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
log = evidence / (name + '.log')
log.write_bytes(result.stdout)
record = {'command': command, 'cwd': str(backend), 'env_overrides': env_delta,
          'exit': result.returncode, 'stop_requested_before': False,
          'stop_requested_after': stop.exists(),
          'test_sha256': hashlib.sha256((backend / 'core/tests/test_ui26_routines_guard.py').read_bytes()).hexdigest(),
          'log_sha256': hashlib.sha256(result.stdout).hexdigest()}
(evidence / (name + '.json')).write_text(json.dumps(record, indent=2) + '\n')
print(json.dumps(record, indent=2))
print(result.stdout.decode()[-1200:])
sys.exit(result.returncode)
