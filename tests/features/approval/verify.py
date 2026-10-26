"""Bounded U11 checks; records actual process exits without hiding failures."""
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
checks=[
 ('frontend',['node','--test','tests/features/approval/approval.test.mjs'],'node.txt','fixture controller/renderer'),
 ('adapter',[sys.executable,'-m','unittest','discover','-s','tests/features/approval','-p','test_*.py'],'adapter.txt','actual I0 App + U11 + protocol fixture'),
 ('lifecycle',[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/approval','-p','test_*.py'],'backend.txt','isolated approval persistence + callbacks'),
 ('core',[sys.executable,'-m','unittest','discover','-s','.local/backend/core/tests','-p','test_ui26_approval.py'],'core.txt','real Core Store temporary DB'),
 ('localization',[sys.executable,'-m','unittest','discover','-s','adapters/tests','-p','test_hermes_approval_patch.py'],'localization.txt','existing patch anchor fixtures'),
 ('http',[sys.executable,'tests/features/approval/http_smoke.py'],'http.txt','isolated real Core/file effect + Hermes protocol fixture')
]
results=[]
for name,command,output,level in checks:
 cwd=ROOT/'.local/backend' if name=='localization' else ROOT
 path=ROOT/'tests/features/approval'/output
 with path.open('w') as log:
  outcome=subprocess.run(command,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
 result={'stage':name,'status':'PASS' if outcome.returncode==0 else 'FAIL','command':command,'cwd':str(cwd),'exit_status':outcome.returncode,'output':str(path.relative_to(ROOT)),'evidence_level':level}
 results.append(result);print(json.dumps(result),flush=True)
(ROOT/'tests/features/approval/verification.json').write_text(json.dumps(results,indent=2)+'\n')
sys.exit(0 if all(r['status']=='PASS' for r in results) else 1)
