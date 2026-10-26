"""Bounded acquisition of import dependencies of the pinned scheduler, no clone."""
import hashlib,json,subprocess,sys,urllib.request
from pathlib import Path
BASE=Path(__file__).parent/'native'
REF='c07501ec411b5364e5b12b7258c25a6a4c758545'
manifest=BASE/'sources.json'
items=json.loads(manifest.read_text())
probe="""import os,tempfile,sys,json
with tempfile.TemporaryDirectory(prefix='u22-native-import-') as d:
 os.environ['HERMES_HOME']=d
 sys.path.insert(0,sys.argv[1])
 try:
  import cron.scheduler
 except ModuleNotFoundError as e:
  print('MISSING='+e.name);raise
 print('IMPORT_OK')
"""
for index in range(45):
 p=subprocess.run([sys.executable,'-c',probe,str(BASE.resolve())],capture_output=True,text=True)
 print(p.stdout,flush=True)
 if p.returncode==0:break
 missing=next((s[8:] for s in p.stdout.splitlines() if s.startswith('MISSING=')),None)
 if not missing or missing.split('.')[0] not in ('agent','hermes_cli','hermes_platform','tools','cron','gateway','acp','hermes_logging','hermes_state','hermes_state_registry','hermes_local','model_tools'):
  print(p.stderr);sys.exit(p.returncode)
 path=missing.replace('.','/')+'.py'
 url=f'https://raw.githubusercontent.com/NousResearch/hermes-agent/{REF}/{path}'
 try:data=urllib.request.urlopen(url,timeout=30).read()
 except urllib.error.HTTPError as e:
  if e.code!=404:raise
  path=missing.replace('.','/')+'/__init__.py'
  url=f'https://raw.githubusercontent.com/NousResearch/hermes-agent/{REF}/{path}'
  data=urllib.request.urlopen(url,timeout=30).read()
 out=BASE/path
 if out.exists():raise RuntimeError('Already retrieved '+path)
 out.parent.mkdir(parents=True,exist_ok=True);out.write_bytes(data)
 items.append({'source':url,'path':str(out),'sha256':hashlib.sha256(data).hexdigest()})
 manifest.write_text(json.dumps(items,indent=2)+'\n')
else:raise RuntimeError('Bounded import budget exhausted')
