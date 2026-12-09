"""Bounded local verification runner; raw output and exact exit statuses."""
import json
import os
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[3]
output = root/'tests/features/org_actual/evidence'
output.mkdir(exist_ok=True)
commands = [
    ['python3.11','-m','unittest','discover','-s','.local/backend/core/tests','-p','test_ui26_org_actual.py','-v'],
    ['python3.11','-m','unittest','discover','-s','tests/features/org_actual','-p','test_*.py','-v'],
    ['node','--test','tests/features/org_actual/feature.test.mjs'],
]
results = []
for index, command in enumerate(commands, 1):
    if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists():
        print('STOP_REQUESTED: preserved source and evidence',flush=True)
        sys.exit(2)
    path = output/('check-'+str(index)+'.log')
    env=dict(os.environ, PYTHONPATH=str(root/'.local/backend'))
    result=subprocess.run(command,cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    path.write_text(result.stdout)
    receipt={'status':'PASS' if result.returncode==0 else 'FAIL','stage':'local_fixture_and_isolated_application',
        'command':command,'exit_status':result.returncode,'expected':'Original scoped assertions hold',
        'actual':result.stdout[-900:],'evidence':str(path.relative_to(root)),'suspected_class':None if result.returncode==0 else 'PRODUCT_DEFECT',
        'reproducibility':'repeat exact command from U16','downstream_impact':['U15','I0']}
    results.append(receipt)
    (output/'checks.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'command':command,'exit_status':result.returncode,'log':str(path)},ensure_ascii=False),flush=True)
sys.exit(1 if any(r['exit_status'] for r in results) else 0)
