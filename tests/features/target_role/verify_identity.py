"""Bounded attempt3 checks; no Git, delegation, provider or production I/O."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import os
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'tests/features/target_role/evidence/repair-attempt3'
PYTHON='/Users/run176504/.local/share/uv/tools/browser-use/bin/python'
YAML='/Users/run176504/.local/share/uv/python/cpython-3.11.16-macos-aarch64-none/lib/python3.11/site-packages'
CHECKS={
 'native-message-identity':[PYTHON,'.local/backend/tests/ui26/target_role/test_message_identity.py','-v'],
 'chat-session':['node','--experimental-loader','./tests/features/target_role/consumer-loader.mjs','--test','tests/features/target_role/chat.test.mjs'],
 'adapter':[sys.executable,'-m','unittest','discover','-s','tests/features/target_role','-p','test_adapter.py','-v'],
 'group-injection-a2':[sys.executable,'-m','unittest','discover','-s','tests/features/target_role','-p','test_repair.py','-v'],
 'dispatch':[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/target_role','-p','test_dispatch.py','-v'],
}

def check(item):
 name,command=item
 if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
 env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(ROOT/'.local/backend')+':'+YAML,'NET':'0','U01_EVIDENCE_DIR':str(OUT),'NODE_OPTIONS':'--experimental-loader='+str(ROOT/'tests/features/target_role/consumer-loader.mjs')}
 result=subprocess.run(command,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=180)
 (OUT/(name+'.log')).write_text(result.stdout)
 row={'command':command,'cwd':str(ROOT),'exit':result.returncode,'status':'PASS' if result.returncode==0 else 'FAIL','log':name+'.log','env':{'NET':'0','PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':env['PYTHONPATH'],'NODE_OPTIONS':env['NODE_OPTIONS']}}
 print(json.dumps(row),flush=True);return row

if __name__=='__main__':
 OUT.mkdir(parents=True,exist_ok=True)
 # Native source assertions create the exact data replayed by the browser.
 native=check(next(iter(CHECKS.items())))
 with ThreadPoolExecutor(max_workers=4) as pool:rows=[native,*pool.map(check,list(CHECKS.items())[1:])]
 if native['exit']==0:rows.append(check(('identity-browser',['node','tests/features/target_role/run-identity-browser.mjs'])))
 (OUT/'verification.json').write_text(json.dumps(rows,indent=2))
 paths=[ROOT/'web/shared/chat/session.js',ROOT/'web/shared/chat/send.js',ROOT/'web/shared/chat/stream.js',ROOT/'web/features/target_role/feature.js',ROOT/'server/features/target_role/feature.py',ROOT/'.local/backend/deploy/hermes/ui26_message_identity.py',ROOT/'.local/backend/tests/ui26/target_role/test_message_identity.py']
 paths += [ROOT.parent/'sources'/name for name in ('hermes-api_server.py','hermes-api_server_runs.py','hermes-run_agent.py')]
 paths += [ROOT.parent/'U25/.local/backend/core/assisthub_core/chat_feedback.py',ROOT.parent/'U13/web/shared/genui-state.js',ROOT.parent/'U13/web/features/gu_renderer/feature.js']
 (OUT/'source-hashes.json').write_text(json.dumps({str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},indent=2))
 raise SystemExit(0 if all(row['exit']==0 for row in rows) else 1)
