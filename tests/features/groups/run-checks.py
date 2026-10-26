"""Capture the scoped commands, actual exits, and candidate file digests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'tests/features/groups/evidence'
OUT.mkdir(parents=True,exist_ok=True)
COMMANDS={
    'core':['python3','-m','unittest','discover','-s','.local/backend/core/tests','-p','test_ui26_groups.py','-v'],
    'adapter':['python3','-m','unittest','discover','-s','tests/features/groups','-p','test_adapter.py','-v'],
    'consumer':['python3.11','-m','unittest','discover','-s','tests/features/groups','-p','test_u01_consumer.py','-v'],
    'actions':['node','--test','tests/features/groups/test_actions.mjs'],
    'syntax':['node','--input-type=module','-e',"await import('./web/features/groups/feature.js'); await import('./web/shared/chat/sides.js'); console.log('ES modules import PASS')"],
}

def run(item):
    name,command=item
    env=dict(os.environ,PYTHONPATH=str(ROOT/'.local/backend/core'))
    try:
        result=subprocess.run(command,cwd=ROOT,env=env,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=180)
        output,code=result.stdout,result.returncode
    except subprocess.TimeoutExpired as error:
        output=(error.stdout or b'')
        if isinstance(output,bytes):output=output.decode('utf-8','replace')
        output+='\nHARNESS TIMEOUT after 180 seconds; behavior not established\n'
        code=124
    path=OUT/(name+'.log');path.write_text(output)
    return {'name':name,'command':command,'exit_status':code,'status':'PASS' if code==0 else 'FAIL','output':str(path.relative_to(ROOT)),
        'evidence_level':'actual Core temp Store + real App/routes; Hermes fixture' if name in ('core','adapter','consumer') else 'actual ES module/action code; contract fixture for HTTP'}

selected=sys.argv[1:] or list(COMMANDS)
if set(selected)-set(COMMANDS):raise SystemExit('unknown check')
suffix='-final' if sys.argv[1:] else ''
with ThreadPoolExecutor(max_workers=1) as pool:
    checks=list(pool.map(run,[(name,COMMANDS[name]) for name in selected]))
files=[]
for relative in ('web/features/groups','web/shared/chat/sides.js','server/features/groups','.local/backend/core/assisthub_core/groups.py','.local/backend/core/assisthub_core/ui26_schema_groups.sql','.local/backend/core/tests/test_ui26_groups.py','tests/features/groups/test_adapter.py','tests/features/groups/test_actions.mjs','tests/features/groups/test_u01_consumer.py'):
    path=ROOT/relative
    files.extend([path] if path.is_file() else [p for p in path.rglob('*') if p.is_file() and '__pycache__' not in p.parts])
manifest={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(set(files))}
(OUT/('source-manifest'+suffix+'.json')).write_text(json.dumps(manifest,indent=2)+'\n')
report={'status':'PASS' if all(c['status']=='PASS' for c in checks) else 'FAIL','stage':'implementation_scoped_checks','observed_at':datetime.now(timezone.utc).isoformat(),'checks':checks,'independent_acceptance':'NOT_RUN - C0 must dispatch gpt-6-luna high; this worker cannot recursively delegate','candidate':'source-manifest'+suffix+'.json; uncommitted assigned feature baseline 2f1dd8c327c014b67253de7e18afc5fafcb70b1e','no_git_commands':True}
(OUT/('checks'+suffix+'.json')).write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
raise SystemExit(0 if report['status']=='PASS' else 1)
