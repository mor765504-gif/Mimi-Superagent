"""Actual finite extract/install/serve; all identities/effects are fixtures."""
import importlib.util, json, os, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('schedule_extract',ROOT/'.github/scripts/check_public_extract.py')
check=importlib.util.module_from_spec(spec);spec.loader.exec_module(check)

class InstalledSchedule(unittest.TestCase):
 def test_installed_serve_default_and_fenced_fixture(self):
  with tempfile.TemporaryDirectory(prefix='s418-') as d:
   root=Path(d).resolve();artifact=root/'extract';stage=root/'stage';home=root/'home';home.mkdir()
   extracted=check.extract_payload(ROOT,artifact,profile='synthetic')
   self.assertEqual(extracted['state'],'extracted',extracted)
   paths=['core/assisthub_core/schedule_admission.py','core/assisthub_core/schedule_notification.py','core/assisthub_core/schedule_worker.py']
   for n in paths:
    self.assertIn(n,extracted['relative_paths']);self.assertEqual((artifact/n).read_bytes(),(ROOT/n).read_bytes())
   config=root/'desired.json';config.write_text(json.dumps(dict(version=1,profile='synthetic',timezone='UTC',model=dict(provider='synthetic',model='synthetic',credential_ref=dict(file=str(root/'absent'),key='api_key')),lark=dict(enabled=False),google_accounts=[],memory=dict(owner_ref='fixture',owner_user_id='fixture',bindings={'work':dict(scope='work:synthetic',read=True,write=True)}),search_backend='disabled',packs=[])))
   env={'PATH':'/usr/bin:/bin','HOME':str(home),'HERMES_HOME':str(home),'TMPDIR':str(root),'PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1','HERMES_ENABLE_PROJECT_PLUGINS':'0'}
   launcher="import runpy,sys;from pathlib import Path;r=Path(sys.argv.pop(1));sys.path[:0]=[str(r/'core'),str(r)];sys.argv[0]='deploy.mimi_cli';runpy.run_module('deploy.mimi_cli',run_name='__main__')"
   p=subprocess.run([sys.executable,'-I','-B','-c',launcher,str(artifact),'install','--root',str(stage),'--config',str(config)],env=env,cwd=home,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=45)
   self.assertEqual(p.returncode,0,p.stdout+p.stderr)
   app=stage/'app'
   for n in paths:self.assertEqual((app/n).read_bytes(),(ROOT/n).read_bytes())
   origin_code='''import importlib,json,sys
from pathlib import Path
r=Path(sys.argv[1]);sys.path[:0]=[str(r/'core'),str(r)]
names=('assisthub_core.server','assisthub_core.schedule_admission','assisthub_core.schedule_notification','assisthub_core.schedule_worker','deploy.mimi_cli.ui26_host','deploy.mimi_cli.finance_import_factory','deploy.mimi_cli.finance_first_import','deploy.mimi_cli.native_import_approval')
for name in names:
 m=importlib.import_module(name);assert Path(m.__file__).resolve().is_relative_to(r.resolve()),(name,m.__file__)
print(json.dumps({'origin_count':len(names)}))'''
   origins=subprocess.run([sys.executable,'-I','-B','-c',origin_code,str(app)],env=env,cwd=home,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=30)
   self.assertEqual(origins.returncode,0,origins.stdout+origins.stderr)
   self.assertEqual(json.loads(origins.stdout),{'origin_count':8})
   child=ROOT/'core/tests/schedule_serve_child_fixture.py'
   runtime=dict(env,PYTHONPATH=os.pathsep.join((str(app/'core'),str(app))))
   p=subprocess.run([sys.executable,'-B',str(child),str(root)],cwd=root,env=runtime,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=40)
   self.assertEqual(p.returncode,0,p.stdout+p.stderr)
   result=json.loads((root/'result.json').read_text());self.assertTrue(result['ok'],result)
   self.assertEqual((result['schema'],result['normal_fake_acks'],result['unknown_fake_attempts']),('41',2,1))
   self.assertEqual(result['cancel_after_fake_effects'],0)
   # Import only test fixture files from source; product modules resolve solely
   # from the installed app, with no source-root PYTHONPATH fallback.
   drain_code="""import importlib.util,sys,types,unittest
from pathlib import Path
app=Path(sys.argv[1]);tests=Path(sys.argv[2]);sys.path[:0]=[str(app/'core'),str(app)]
core=types.ModuleType('core');core.__path__=[];pkg=types.ModuleType('core.tests');pkg.__path__=[str(tests)]
sys.modules['core']=core;sys.modules['core.tests']=pkg
spec=importlib.util.spec_from_file_location('installed_drain_fixture',tests/'test_schedule_review341_regression.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
import assisthub_core.server,assisthub_core.schedule_admission,deploy.mimi_cli.ui26_host
for module in (assisthub_core.server,assisthub_core.schedule_admission,deploy.mimi_cli.ui26_host):
 assert Path(module.__file__).resolve().is_relative_to(app.resolve()),module.__file__
suite=unittest.TestSuite(m.Review341(n) for n in ('test_stop_waits_for_inflight_queue_handler','test_stop_drains_queue_after_commit_before_reply'))
r=unittest.TextTestRunner(verbosity=2).run(suite);sys.exit(not r.wasSuccessful())"""
   drain=subprocess.run([sys.executable,'-I','-B','-c',drain_code,str(app),str(ROOT/'core/tests')],cwd=root,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=35)
   self.assertEqual(drain.returncode,0,drain.stdout+drain.stderr)
   self.assertIn('Ran 2 tests',drain.stderr)
   default=root/'default';default.mkdir()
   clean=dict(runtime,ASSISTHUB_DB_PATH=str(default/'db'),ASSISTHUB_BLOB_DIR=str(default/'blobs'),ASSISTHUB_CORE_SOCKET=str(default/'core.sock'),ASSISTHUB_CORE_HOST_SOCKET=str(default/'host.sock'))
   proc=subprocess.Popen([sys.executable,'-B','-m','assisthub_core.server'],cwd=default,env=clean,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
   try:
    from assisthub_core.core_protocol import CoreClient,CoreError
    deadline=time.monotonic()+10
    while True:
     try:client=CoreClient(default/'host.sock',timeout=.2);client.ping();break
     except Exception:
      if proc.poll() is not None or time.monotonic()>deadline:raise AssertionError('default Core startup failed')
      time.sleep(.05)
    with self.assertRaises(CoreError) as refused:client.call('ui26_schedule_worker',{'operation':'step','args':{}})
    self.assertEqual(refused.exception.code,'SERVICE_UNAVAILABLE')
    with self.assertRaises(CoreError) as refused:client.call('enterprise_finance',{'selector':'fixture','operation':'import_prepare','args':{'upload_key':'x','request_key':'y','pages':[1]}})
    self.assertEqual(refused.exception.code,'SERVICE_UNAVAILABLE')
   finally:
    if proc.poll() is None:proc.send_signal(signal.SIGTERM)
    _,errors=proc.communicate(timeout=10)
   self.assertEqual(proc.returncode,0,errors)
