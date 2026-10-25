"""Bounded local verification; no Git, remote network, recursion or publication."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'tests/features/target_role/evidence/repair-attempt4'
PYTHON='/Users/run176504/.local/share/uv/tools/browser-use/bin/python'
YAML='/Users/run176504/.local/share/uv/python/cpython-3.11.16-macos-aarch64-none/lib/python3.11/site-packages'
CHECKS={
'observation':[PYTHON,'-m','unittest','discover','-s','tests/features/target_role','-p','test_observation.py','-v'],
'native-message-identity':[PYTHON,'.local/backend/tests/ui26/target_role/test_message_identity.py','-v'],
'chat-session':['node','--test','tests/features/target_role/chat.test.mjs','tests/features/target_role/drafts.test.mjs'],
'adapter':[PYTHON,'-m','unittest','discover','-s','tests/features/target_role','-p','test_adapter.py','-v'],
'group-injection':[PYTHON,'-m','unittest','discover','-s','tests/features/target_role','-p','test_repair.py','-v'],
'u13-identity':['node','--test','../U13/tests/features/gu_renderer/u01-identity.test.mjs'],
'u10-consumer':['node','--test','../U10/tests/features/asr/asr.test.mjs','../U10/tests/features/asr/recovery.test.mjs'],
}
def check(item):
    name,cmd=item
    if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
    env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(ROOT/'.local/backend')+':'+YAML,'NODE_OPTIONS':'--experimental-loader='+str(ROOT/'tests/features/target_role/consumer-loader.mjs'),'U01_EVIDENCE_DIR':str(OUT),'UI26_U01_ROOT':str(ROOT),'NET':'1'}
    result=subprocess.run(cmd,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=180)
    (OUT/(name+'.log')).write_text(result.stdout)
    row={'name':name,'command':cmd,'cwd':str(ROOT),'exit':result.returncode,'status':'PASS' if result.returncode==0 else 'FAIL','log':name+'.log','env':{k:env[k] for k in ('PYTHONDONTWRITEBYTECODE','PYTHONPATH','NODE_OPTIONS','U01_EVIDENCE_DIR','UI26_U01_ROOT','NET')}}
    print(json.dumps(row),flush=True);return row
if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    # The U14 regression consumes the native-generated App recording, so native
    # generation is sequential; all remaining independent checks are batched.
    rows=[check(('native-message-identity',CHECKS['native-message-identity']))]
    with ThreadPoolExecutor(max_workers=4) as pool:rows.extend(pool.map(check,[(n,c) for n,c in CHECKS.items() if n!='native-message-identity']))
    rows.append(check(('identity-browser',['node','tests/features/target_role/run-identity-browser.mjs'])))
    rows.append(check(('draft-browser',['node','tests/features/target_role/run-draft-browser.mjs'])))
    (OUT/'verification.json').write_text(json.dumps(rows,indent=2))
    raise SystemExit(0 if all(r['exit']==0 for r in rows) else 1)
