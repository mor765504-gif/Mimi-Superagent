"""Directly affected native/authority checks; no Git, browser, host or external calls."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
if sys.version_info < (3,10):
    raise SystemExit('Pinned Hermes uses Python 3.10+ syntax; run this check with python3.11')
checks=[
    ('native_call_path','tests/ui26/approval','test_native_call_path.py','a3-native.txt','patched pinned native functions/full approval modules + real temporary Core + actual owned-file subprocess effect'),
    ('authority_lifecycle','tests/ui26/approval','test_lifecycle.py','a3-lifecycle.txt','existing authorization/cancel/replay/compensation/stop assertions'),
    ('historical_producer_compatibility','tests/ui26/approval','test_native_source.py','a3-a2-compat.txt','a2 explicit producer helper and authority tests; historical guard double remains labelled'),
    ('core_claim_and_persistence','core/tests','test_ui26_approval.py','a3-core.txt','existing real Core persistence and execution-claim race')
]
def run(check):
    name,directory,pattern,output,level=check
    command=[sys.executable,'-m','unittest','discover','-s',str(ROOT/'.local/backend'/directory),'-p',pattern,'-v']
    with (ROOT/'tests/features/approval'/output).open('w') as log:
        result=subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
            env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
    entry=dict(stage=name,status='PASS' if result.returncode==0 else 'FAIL',command=command,cwd=str(ROOT),exit_status=result.returncode,
        evidence_level=level,output='tests/features/approval/'+output)
    print(json.dumps(entry),flush=True)
    return entry
with ThreadPoolExecutor(max_workers=len(checks)) as pool:
    results=list(pool.map(run,checks))
patch=ROOT/'.local/backend/deploy/hermes/patch_hermes_approval.py'
evidence=dict(python=sys.version,executable=sys.executable,platform=platform.platform(),
    baseline={'lab':'c724f6d70c9d3811d903895c9d64fcac80901e32','backend':'a48b58345f87e23e61235503863351ebf75a858c',
              'native':'c07501ec411b5364e5b12b7258c25a6a4c758545','origin':'C0 supplied plus preserved a2 changes; no Git revalidation'},
    patch_sha256=hashlib.sha256(patch.read_bytes()).hexdigest(),results=results)
(ROOT/'tests/features/approval/verification-a3.json').write_text(json.dumps(evidence,indent=2)+'\n')
sys.exit(0 if all(item['status']=='PASS' for item in results) else 1)
