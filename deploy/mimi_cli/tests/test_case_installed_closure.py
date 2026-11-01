"""Finite installer / registered-original Case UDS, synthetic identities only."""
import importlib.util,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('case_extract_check',ROOT/'.github/scripts/check_public_extract.py')
check=importlib.util.module_from_spec(spec);spec.loader.exec_module(check)

class InstalledCaseClosure(unittest.TestCase):
 def test_actual_installed_case_and_default(self):
  with tempfile.TemporaryDirectory(prefix='case442-') as d:
   base=Path(d).resolve();extract=base/'extract';install=base/'install';home=base/'home';home.mkdir()
   result=check.extract_payload(ROOT,extract,profile='synthetic');self.assertEqual(result['state'],'extracted',result)
   env={'PATH':'/usr/bin:/bin','HOME':str(home),'HERMES_HOME':str(home),'TMPDIR':str(base),'PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1','HERMES_ENABLE_PROJECT_PLUGINS':'0'}
   code="import importlib,sys;from pathlib import Path;r=Path(sys.argv[1]);sys.path[:0]=[str(r/'core'),str(r)];m=importlib.import_module('deploy.mimi_cli.case_host');assert Path(m.__file__).resolve().is_relative_to(r.resolve());print(m.__file__)"
   p=subprocess.run([sys.executable,'-I','-B','-c',code,str(extract)],cwd=base,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=20)
   self.assertEqual(p.returncode,0,p.stdout+p.stderr)
   config=base/'desired.json';config.write_text(json.dumps(dict(version=1,profile='synthetic',timezone='UTC',model=dict(provider='synthetic',model='synthetic',credential_ref=dict(file=str(base/'absent'),key='api_key')),lark=dict(enabled=False),google_accounts=[],memory=dict(owner_ref='fixture',owner_user_id='fixture',bindings={'work':dict(scope='work:synthetic',read=True,write=True)}),search_backend='disabled',packs=[])))
   launcher="import runpy,sys;from pathlib import Path;r=Path(sys.argv.pop(1));sys.path[:0]=[str(r/'core'),str(r)];sys.argv[0]='deploy.mimi_cli';runpy.run_module('deploy.mimi_cli',run_name='__main__')"
   p=subprocess.run([sys.executable,'-I','-B','-c',launcher,str(extract),'install','--root',str(install),'--config',str(config)],cwd=base,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=45)
   self.assertEqual(p.returncode,0,p.stdout+p.stderr);app=install/'app'
   self.assertEqual((app/'deploy/mimi_cli/case_host.py').read_bytes(),(ROOT/'deploy/mimi_cli/case_host.py').read_bytes())
   default=base/'default';default.mkdir()
   default_code='''from pathlib import Path
import sys
from contextlib import contextmanager
r=Path(sys.argv[1]);sys.path[:0]=[str(r/'core'),str(r)]
from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient,CoreError
from deploy.mimi_cli.enterprise_service import EnterpriseService
@contextmanager
def no_session(_):yield None
p=Path.cwd();s=CoreServer(p/'db',p/'blobs',p/'sock',host_socket_path=p/'host.sock')
service=EnterpriseService(s.store,no_session).bind(s.services)
assert 'enterprise_finance' in s.services.enterprise_hosts and 'enterprise_cases' not in s.services.enterprise_hosts
s.start()
try:
 c=CoreClient(p/'host.sock')
 for domain,args in [('enterprise_finance',{'selector':'synthetic','operation':'list_materials','args':{}}),('enterprise_cases',{'selector':'synthetic','operation':'list','args':{'case_id':'missing'}})]:
  try:c.call(domain,args)
  except CoreError as exc:assert exc.code in ('SERVICE_REJECTED','SERVICE_UNAVAILABLE'),exc.code
  else:raise AssertionError(domain+' accepted')
 import deploy.mimi_cli.enterprise_service as m
 assert Path(m.__file__).resolve().is_relative_to(r.resolve())
 print('DEFAULT_DENY_FINANCE_BOUND')
finally:s.stop()'''
   p=subprocess.run([sys.executable,'-I','-B','-c',default_code,str(app)],cwd=default,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=30)
   self.assertEqual(p.returncode,0,p.stdout+p.stderr);self.assertIn('DEFAULT_DENY_FINANCE_BOUND',p.stdout)
   dual=base/'dual';dual.mkdir()
   self.assertEqual(list(dual.iterdir()),[])
   fixture=ROOT/'deploy/mimi_cli/tests/case_dual_fixture.py'
   p=subprocess.run([sys.executable,'-I','-B',str(fixture),str(app)],cwd=dual,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=60)
   self.assertEqual(p.returncode,0,p.stdout+p.stderr)
   for marker in ('INSTALLED_PRODUCT_ORIGINS_OK','DUAL_CASE_OK','NORMAL_SHUTDOWN'):self.assertIn(marker,p.stdout)
   print('CASE_FIXTURE',p.stdout.strip(),flush=True)
   # 467 helper assumes cwd is disposable: isolate it from all source trees.
   continuation=base/'continuation';continuation.mkdir()
   self.assertEqual(list(continuation.iterdir()),[])
   fixture=ROOT/'deploy/mimi_cli/tests/case_continuation_fixture.py'
   continuation_code="""import runpy,sys
from pathlib import Path
fixture,app=sys.argv[1:];sys.argv=[fixture,app]
runpy.run_path(fixture,run_name='__main__')
checked=[]
for name,module in tuple(sys.modules.items()):
 if name.startswith(('assisthub_core','adapters','deploy.mimi_cli','deploy.hermes')):
  path=getattr(module,'__file__',None)
  if path:
   assert Path(path).resolve().is_relative_to(Path(app).resolve()),(name,path)
   checked.append(name)
assert {'deploy.mimi_cli.case_host','deploy.mimi_cli.enterprise_service','assisthub_core.server'} <= set(checked)
print('CONTINUATION_INSTALLED_ORIGINS_OK',len(checked),flush=True)
"""
   p=subprocess.run([sys.executable,'-I','-B','-c',continuation_code,str(fixture),str(app)],cwd=continuation,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=60)
   self.assertEqual(p.returncode,0,p.stdout+p.stderr)
   self.assertIn('LARGE_CASE_CHUNKS_OK 300453',p.stdout)
   self.assertIn('CONTINUATION_INSTALLED_ORIGINS_OK',p.stdout)
   print('CONTINUATION_FIXTURE',p.stdout.strip(),flush=True)
