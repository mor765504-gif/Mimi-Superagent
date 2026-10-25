"""Bounded affected checks, with exact commands, outputs and exits for C0."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
DEST = ROOT/'tests/features/target_role/evidence/repair-attempt2'
CHECKS = {
    'u02-binding': [sys.executable,'tests/features/target_role/run_u02_checks.py','binding'],
    'u02-consumer': [sys.executable,'tests/features/target_role/run_u02_checks.py','consumer'],
    'u01-adapter': [sys.executable,'-m','unittest','discover','-s','tests/features/target_role','-p','test_adapter.py','-v'],
    'u01-chat-session': ['node','--test','tests/features/target_role/chat.test.mjs'],
    'u01-dispatch-contract': [sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/target_role','-p','test_*.py','-v'],
}


def run(item):
    name, command = item
    env = {**os.environ,'NET':'1','PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(ROOT/'.local/backend')}
    if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():
        raise RuntimeError('STOP_REQUESTED')
    result = subprocess.run(command,cwd=ROOT,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=240)
    (DEST/(name+'.log')).write_text(result.stdout)
    receipt = {'command':command,'cwd':str(ROOT),'env':{'NET':'1','PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':env['PYTHONPATH']},
               'exit':result.returncode,'status':'PASS' if result.returncode==0 else 'FAIL','evidence':str(DEST/(name+'.log'))}
    print(json.dumps(receipt),flush=True)
    return receipt


if __name__ == '__main__':
    DEST.mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(max_workers=len(CHECKS)) as pool:
        results = list(pool.map(run,CHECKS.items()))
    (DEST/'verification.json').write_text(json.dumps(results,indent=2))
    raise SystemExit(0 if all(r['exit']==0 for r in results) else 1)
