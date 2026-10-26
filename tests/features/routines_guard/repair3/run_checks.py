"""Focused final local checks; preserve old run logs, fail on any child failure."""
from pathlib import Path
import subprocess,sys,os,json,hashlib,platform,datetime
ROOT=Path(__file__).resolve().parents[4]
OUT=Path(__file__).parent
commands=[
 ('native-final',[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/routines_guard','-p','test_native_hooks.py','-v']),
 ('source-timer-final',[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/routines_guard','-p','test_source_timer.py','-v']),
 ('core-final',[sys.executable,'-m','unittest','discover','-s','.local/backend/core/tests','-p','test_ui26_routines_guard.py','-v']),
 ('api-final',[sys.executable,'-m','unittest','discover','-s','tests/features/routines_guard','-p','test_*.py','-v']),
 ('frontend-final',['node','--test','tests/features/routines_guard/frontend.test.mjs'])]
checks=[]
for name,command in commands:
 if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():raise SystemExit('STOP_REQUESTED')
 log=OUT/(name+'.log')
 if log.exists():raise RuntimeError('Preserve previous evidence: '+str(log))
 environment={'PATH':os.environ['PATH'],'PYTHONDONTWRITEBYTECODE':'1',
     'PYTHONPATH':str(ROOT/'.local/backend/core')+os.pathsep+str(OUT/'deps')}
 result=subprocess.run(command,cwd=ROOT,env=environment,capture_output=True,text=True,timeout=60)
 log.write_text(result.stdout+result.stderr)
 checks.append({'command':command,'exit':result.returncode,'log':log.name})
 print(name,'exit',result.returncode,flush=True)
 if result.returncode:
  print(result.stderr[-4500:]);break
(OUT/'final-checks.json').write_text(json.dumps({'environment':platform.platform(),'python':sys.version,
 'observed_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'checks':checks},indent=2)+'\n')
raise SystemExit(0 if len(checks)==len(commands) and all(c['exit']==0 for c in checks) else 1)
