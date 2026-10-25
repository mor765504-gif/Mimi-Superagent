"""Actual HTTP host + actual Core temporary DB/file effects; Hermes fixture."""
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[3]
base='http://127.0.0.1:18410'
def request(path,body=None):
 req=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=4) as response:return json.load(response)
def command(a,operation,key,**extra):
 return request('/api/features/approval/items/'+a['approval_id']+'/'+operation,{'session_id':a['session_id'],'run_id':a['run_id'],'request_id':a['request_id'],'expected_version':a['version'],'request_key':key,**extra})
def main():
 with (ROOT/'tests/features/approval/isolated-server.txt').open('w') as output:
  process=subprocess.Popen([sys.executable,str(ROOT/'tests/features/approval/isolated_app.py')],stdout=output,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
  try:
   for attempt in range(40):
    if process.poll() is not None:raise RuntimeError('Isolated server exited early')
    try:items=request('/api/features/approval/items?session_id=s1')['items'];break
    except OSError:time.sleep(.1)
   else:raise RuntimeError('Isolated app did not start')
   a,b,c=items
   assert c['status']=='expired'
   a=command(a,'decision','approve1',choice='once');assert a['status']=='authorized' and a['receipt'] is None
   a=command(a,'undo','undo1');assert a['status']=='cancelled'
   a=request('/api/test/execute',{'approval_id':a['approval_id']});assert a['status']=='cancelled'
   assert request('/api/test/evidence')['effects']==[]
   b=command(b,'decision','approve2',choice='once');assert b['status']=='authorized'
   b=request('/api/test/execute',{'approval_id':b['approval_id']});assert b['status']=='succeeded'
   assert request('/api/test/evidence')['effects']==['effect2']
   receipt=b['receipt'];b=command(b,'undo','undo2');assert b['undo']['status']=='compensated' and b['receipt']==receipt and b['status']=='succeeded'
   b=command(b,'stop','stop2');assert b['run_status']=='stopping'
   evidence=request('/api/test/evidence');assert evidence['effects']==[] and evidence['calls'][-1]['path']=='/v1/runs/r1/stop'
   print(json.dumps({'status':'PASS','evidence_level':'isolated real Core app + Hermes protocol fixture','checks':['expired_not_executed','authorization_before_result','cancel_prevents_file_write','action_receipt_and_file_readback','compensation_file_removal_preserves_original_receipt','stop_original_run'],'actual':evidence},ensure_ascii=False,indent=2))
  finally:
   process.terminate();process.wait(timeout=5)
if __name__=='__main__':main()
