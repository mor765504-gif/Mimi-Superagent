"""C0/local isolated replay. Never invokes live job/HTTP/systemd/SSH or Git."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).parent / 'evidence/U08-a3'
OUT.mkdir(parents=True, exist_ok=True)
if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
    raise SystemExit('STOP_REQUESTED: no verification started')
command = [sys.executable, '-m', 'unittest', 'discover', '-s', '.local/backend/tests/ui26/preferences', '-p', 'test_*.py', '-v']
env = {**os.environ, 'PYTHONDONTWRITEBYTECODE':'1'}
result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True)
log = OUT / 'focused-final.log'
log.write_text(result.stdout + result.stderr)
receipt = {'command':command, 'cwd':str(ROOT), 'exit':result.returncode,
           'result':'PASS' if result.returncode==0 else 'FAIL',
           'evidence_level':'temporary real Core + actual legacy main in child; external effects captured; native cron adapter boundary fixture',
           'log':str(log.relative_to(ROOT)),
           'fixed_inputs':{'lab':'605794fcc43c968a1a27cc6feec191692ddd419c',
                           'backend':'8ed6ef9108a34d116aea0fd6b1f9c3f6fb954be6',
                           'legacy_bili':'e49f38bce1d83c54bb26716f95f362b343be631a',
                           'hermes':'c07501ec411b5364e5b12b7258c25a6a4c758545'},
           'remaining':['numerical policy/source pending','I0/U07/U22 native wiring','independent Luna high by C0','final real candidate/live by C0']}
(OUT/'verification.json').write_text(json.dumps(receipt,indent=2)+'\n')
print(json.dumps(receipt,indent=2))
raise SystemExit(result.returncode)
