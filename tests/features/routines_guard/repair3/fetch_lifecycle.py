"""Fetch only missing native imports reached by the actual lifecycle test."""
import hashlib,json,re,subprocess,sys,urllib.request,os
from pathlib import Path
BASE=Path(__file__).parent/'native'
p=BASE/'sources.json';items=json.loads(p.read_text())
logs=Path(__file__).parent/'dependency-runs';logs.mkdir(exist_ok=True)
cmd=[sys.executable,'-m','unittest','discover','-s','.local/backend/tests/ui26/routines_guard','-p','test_native_hooks.py','-k','test_native_lifecycle_result_failure_replay_restart_tick','-v']
for index in range(45):
 run=subprocess.run(cmd,capture_output=True,text=True,timeout=45,env={'PATH':os.environ['PATH'],'PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str((Path(__file__).parent/'deps').resolve())})
 (logs/f'{len(list(logs.glob("*.log"))):02}.log').write_text('COMMAND '+repr(cmd)+'\nEXIT '+str(run.returncode)+'\n'+run.stdout+run.stderr)
 if run.returncode==0:
  print('LIFECYCLE_PASS');break
 missing=re.search(r"No module named '([^']+)'",run.stderr)
 if not missing:
  named=re.search(r"ImportError: cannot import name '([^']+)' from (?:partially initialized module )?'([^']+)'",run.stderr)
  if not named:
   print(run.stderr[-6000:]);sys.exit(run.returncode)
  module=named[2]+'.'+named[1]
 else:module=missing[1];print('MISSING',module,flush=True)
 if module.split('.')[0] not in ('agent','hermes_cli','hermes_platform','tools','cron','gateway','hermes_logging','hermes_state','hermes_state_registry','hermes_state_wal','hermes_state_common','hermes_state_ids','hermes_local','model_tools'):
  print(run.stderr);sys.exit(run.returncode)
 path=module.replace('.','/')+'.py'
 url='https://raw.githubusercontent.com/NousResearch/hermes-agent/c07501ec411b5364e5b12b7258c25a6a4c758545/'+path
 try:data=urllib.request.urlopen(url,timeout=30).read()
 except urllib.error.HTTPError as e:
  if e.code!=404:raise
  path=module.replace('.','/')+'/__init__.py';url=url[:-3]+'/__init__.py';data=urllib.request.urlopen(url,timeout=30).read()
 out=BASE/path
 if out.exists():raise RuntimeError('Already retrieved '+path)
 out.parent.mkdir(parents=True,exist_ok=True);out.write_bytes(data)
 items.append({'source':url,'path':str(out),'sha256':hashlib.sha256(data).hexdigest()});p.write_text(json.dumps(items,indent=2)+'\n')
else:raise RuntimeError('Dependency budget exceeded')
