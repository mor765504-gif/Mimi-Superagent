"""Actual serve on private finite payload bytes + explicitly listed proposed delta.

No installer; the staged app is a test fixture, not a deployed release.
"""
import json,os,subprocess,sys,tempfile,unittest,time,signal
from pathlib import Path
from unittest.mock import patch
import deploy.mimi_cli.payload as p
EXTRA=(
 'core/assisthub_core/schedule_admission.py','core/assisthub_core/schedule_notification.py','core/assisthub_core/schedule_worker.py',
 'core/assisthub_core/groups.py','core/assisthub_core/goals.py','core/assisthub_core/feed_state.py','core/assisthub_core/chat_feedback.py','core/assisthub_core/preferences.py','core/assisthub_core/ui26_routines.py',
 'deploy/mimi_cli/ui26_host.py','deploy/mimi_cli/ui26_connections.py','deploy/hermes/ui26_blocks.py','deploy/hermes/ui26_actions.py',
)
class ServeFixture(unittest.TestCase):
 def test_finite_snapshot_trusted_serve(self):
  root=Path(tempfile.mkdtemp(prefix='serve410-')).resolve();stage=root/'stage'
  with patch.object(p,'DISTRIBUTION_FILES',p.DISTRIBUTION_FILES+EXTRA): files=p.payload(stage,'synthetic')
  for path,data in files.items():path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
  app=stage/'app';assert (app/'core/assisthub_core/schema_v41.sql').is_file()
  child=Path(__file__).with_name('schedule_serve_child_fixture.py')
  env={'PATH':'/usr/bin:/bin','TMPDIR':str(root),'PYTHONPATH':os.pathsep.join((str(app/'core'),str(app))),
       'PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1'}
  run=subprocess.run([sys.executable,'-B',str(child),str(root)],cwd=root,env=env,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=35)
  self.assertEqual(run.returncode,0,run.stdout+run.stderr)
  result=json.loads((root/'result.json').read_text());self.assertTrue(result.get('ok'),result)
  self.assertEqual(result['schema'],'42');self.assertEqual(result['normal_fake_acks'],2);self.assertEqual(result['unknown_fake_attempts'],1)
  # The actual unconfigured executable remains inert, on a separate fixture Store.
  default=root/'default';default.mkdir()
  clean={'PATH':'/usr/bin:/bin','PYTHONPATH':os.pathsep.join((str(app/'core'),str(app))),
   'PYTHONDONTWRITEBYTECODE':'1','PYTHONNOUSERSITE':'1','TMPDIR':str(root),
   'ASSISTHUB_DB_PATH':str(default/'db'),'ASSISTHUB_BLOB_DIR':str(default/'blobs'),
   'ASSISTHUB_CORE_SOCKET':str(default/'core.sock'),'ASSISTHUB_CORE_HOST_SOCKET':str(default/'host.sock')}
  proc=subprocess.Popen([sys.executable,'-B','-m','assisthub_core.server'],cwd=default,env=clean,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
  try:
   from assisthub_core.core_protocol import CoreClient,CoreError
   until=time.monotonic()+10
   while True:
    try:client=CoreClient(default/'host.sock',timeout=.2);client.ping();break
    except Exception:
     if proc.poll() is not None or time.monotonic()>until:raise AssertionError('default Core startup failed')
     time.sleep(.05)
   with self.assertRaises(CoreError) as denied:client.call('ui26_schedule_worker',{'operation':'step','args':{}})
   self.assertEqual(denied.exception.code,'SERVICE_UNAVAILABLE')
  finally:
   if proc.poll() is None:proc.send_signal(signal.SIGTERM)
   _,errors=proc.communicate(timeout=10)
  self.assertEqual(proc.returncode,0,errors)
  print(json.dumps({'fixture_root':str(root),'outcome':result,'explicit_extra':EXTRA}))
if __name__=='__main__':unittest.main(verbosity=2)
