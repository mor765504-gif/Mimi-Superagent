"""Original assertions + directly affected approval lifecycle, no Git/network."""
import json
import os
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parents[3]
checks=[
 ('original_frontend',['node','--test','tests/features/approval/approval.test.mjs'],ROOT,'a2-node.txt','original controller assertions'),
 ('original_adapter',[sys.executable,'-m','unittest','discover','-s','tests/features/approval','-p','test_*.py'],ROOT,'a2-adapter.txt','original host/adapter assertions'),
 ('approval_lifecycle_and_native_source',[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/approval','-p','test_*.py'],ROOT,'a2-backend.txt','original authority lifecycle + exact extracted native producer/route; real Core temporary Store; missing native tool guard wait is a double'),
 ('original_core',[sys.executable,'-m','unittest','discover','-s','.local/backend/core/tests','-p','test_ui26_approval.py'],ROOT,'a2-core.txt','original real Core persistence/race assertions'),
 ('original_localization',[sys.executable,'-m','unittest','discover','-s','adapters/tests','-p','test_hermes_approval_patch.py'],ROOT/'.local/backend','a2-localization.txt','original patch anchor assertions')
]
results=[]
for stage,command,cwd,output,level in checks:
 with (ROOT/'tests/features/approval'/output).open('w') as log:
  done=subprocess.run(command,cwd=cwd,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
 result=dict(stage=stage,status='PASS' if done.returncode==0 else 'FAIL',command=command,cwd=str(cwd),exit_status=done.returncode,evidence_level=level,output='tests/features/approval/'+output)
 results.append(result);print(json.dumps(result),flush=True)
(ROOT/'tests/features/approval/verification-a2.json').write_text(json.dumps(results,indent=2)+'\n')
sys.exit(0 if all(r['status']=='PASS' for r in results) else 1)
