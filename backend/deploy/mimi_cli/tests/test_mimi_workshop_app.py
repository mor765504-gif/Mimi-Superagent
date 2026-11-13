"""Owned ProductRuntime composition: controlled model; real C1 and native work."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_mimi_product_runtime import _FIRST_PROBE


@unittest.skipUnless(os.environ.get('MIMI_KERNEL_FIXTURE'), 'prepared kernel fixture not configured')
class WorkshopAppTest(unittest.TestCase):
    def test_runtime_native_task_through_workshop_routes(self):
        source=Path(os.environ['MIMI_KERNEL_FIXTURE']).resolve(strict=True)
        with tempfile.TemporaryDirectory(prefix='workshop-product-',dir='/tmp') as name:
            root=Path(name).resolve(); root.chmod(0o700)
            for name in ('kernel','native-tools'): (root/name).symlink_to(source/name,target_is_directory=True)
            setup=root/'mimi-setup.json'; setup.write_bytes((source/'mimi-setup.json').read_bytes()); setup.chmod(0o600)
            auth=root/'authority'; auth.mkdir(mode=0o700)
            for name in ('issuer.key','local-password','native-bearer'):
                f=auth/name; f.write_text('controlled-'+name+'-'+'x'*40); f.chmod(0o600)
            workspace=root/'workspace'; workspace.mkdir(); (workspace/'baseline.txt').write_text('baseline\n')
            subprocess.run(['git','init','-q','-b','main',str(workspace)],check=True)
            subprocess.run(['git','-C',str(workspace),'add','baseline.txt'],check=True)
            subprocess.run(['git','-C',str(workspace),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture'],check=True)
            base=subprocess.run(['git','-C',str(workspace),'rev-parse','HEAD'],check=True,stdout=subprocess.PIPE,text=True).stdout.strip()
            bare=root/'target.git'; subprocess.run(['git','clone','-q','--bare',str(workspace),str(bare)],check=True)
            (workspace/'sample.txt').write_text('controlled local data\n')
            subprocess.run(['git','-C',str(workspace),'add','sample.txt'],check=True)
            subprocess.run(['git','-C',str(workspace),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','candidate'],check=True)
            subprocess.run(['git','-C',str(workspace),'push','-q',str(bare),'HEAD:refs/heads/staging'],check=True)
            script=_FIRST_PROBE.replace("workspace=str(root),", "workspace=str(root/'workspace'),")
            mount="""
 from deploy.mimi_cli.mimi_workshop import build as build_workshop
 opts, workshop_cleanup=build_workshop(core_host=r.core.services, profile_host=app.services['mimi_profiles'],
     native=r.kernel.runner._mimi_orchestration.runtime,scope=('owner','default'),workspace=root/'workspace',
     repo_id='fixture',state_dir=root,execution_profiles={'inherit':{'source_profile':'default'}},
     acceptance={'base_ref':os.environ['MIMI_FIXTURE_BASE'],'inputs':['sample.txt'],'checks':{'read-check':[sys.executable,'-c',"from pathlib import Path; assert Path('sample.txt').read_text().strip() == 'controlled local data'"]}},
     delivery={'git_dir':str(root/'target.git'),'target_ref':'refs/heads/main'})
 app.services.update(opts['services']); app.services['org_formal']=opts['registry']
 print('WORKSHOP_MOUNTED',flush=True)
"""
            script=script.replace("import json, os, pathlib, threading, urllib.request, urllib.error", "import json, os, pathlib, threading, urllib.request, urllib.error, sys")
            anchor=" app=r.start();print('STARTED',flush=True)"
            assert anchor in script
            script=script.replace(anchor,anchor+'\n'+mount)
            extra="""
  def workshop(method, path, data=None):
   q=urllib.request.Request(url+path,data=json.dumps(data).encode() if data is not None else None,
      method=method,headers={'Content-Type':'application/json','Cookie':cookie,'Origin':url})
   with urllib.request.urlopen(q,timeout=30) as res:return json.load(res)
  with urllib.request.urlopen(url+'/',timeout=10) as response:
   assert response.status==200 and b'<html' in response.read().lower()
  with urllib.request.urlopen(url+'/web/shell/feature-registry.generated.js',timeout=10) as response:
   registry=response.read(); assert b'workshop_redo' in registry and b'workshop_flags' in registry
  import time
  for _ in range(100):
   snap=workshop('GET','/api/features/workshop_redo/tasks')
   if snap['tasks'] and snap['attempts'] and snap['attempts'][0].get('quiet'):break
   time.sleep(.1)
  assert len(snap['tasks'])==1 and snap['attempts'][0]['quiet'], 'NATIVE_QUIET_NOT_OBSERVED'
  task=snap['tasks'][0]; aid=task['current_attempt_id']; tid=task['spec']['task_id']
  collected=workshop('POST','/api/features/workshop_redo/collect',dict(task_id=tid,attempt_id=aid,expected_version=snap['revision'],request_key='app-collect'))
  assert collected['status']=='collected' and collected['result']['verification']=='verified'
  view=workshop('GET','/api/features/workshop_accept/current?task_id='+tid)
  body={k:view[k] for k in ('task_id','attempt_id','expected_revision','base_sha','candidate_sha','acceptance_refs')};body['request_key']='app-accept'
  accepted=workshop('POST','/api/features/workshop_accept/dispatch',body)
  assert accepted['accepted'] is True and accepted['file_manifest_sha'].startswith('sha256:'), (accepted.get('state'),accepted.get('reason'),accepted.get('checks'))
  preview=workshop('POST','/api/features/workshop_deliver/preview',{'task_id':tid})
  assert preview['configured'] is True and preview['candidate_sha']==accepted['combined_sha']
  binding=workshop('GET','/api/features/workshop_deliver/binding?task_id='+tid)
  delivery={k:binding[k] for k in ('task_id','request_key','run_id','op_id','target_ref','action_ref','expected_target_version')}
  delivered=workshop('POST','/api/features/workshop_deliver/execute',delivery)
  assert delivered['delivered'] is True and workshop('POST','/api/features/workshop_deliver/reconcile',delivery)['delivered'] is True
  native=r.kernel.runner._mimi_orchestration.runtime
  with native.store.lock: original=native.store.get('tasks',tid)
  ctx=dict(principal_ref=original['principal_ref'],scope_ref=original['scope_ref'],origin_event_id='synthetic-incident-app',writer_epoch=native.writer_epoch,ui26_turn_ref=original['ui26_turn_ref'])
  node=dict(node_key='incident',goal='Return child fixture result',context_refs=[],result_rule={'kind':'native_check','name':'native_summary_equals','expected':'never-fixture-marker'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
  async def submit_incident():return native.submit_plan(ctx,'app-incident',1,[node],[])
  submitted=r._async(submit_incident());assert submitted['outcome']=='ACCEPTED'
  incident_task=submitted['refs']['incident']
  for _ in range(160):
   incidents=workshop('GET','/api/features/workshop_flags/incidents')['incidents']
   match=next((x for x in incidents if x.get('task_id')==incident_task),None)
   if match:break
   time.sleep(.1)
  assert match is not None,'NATIVE_FLAG_NOT_OBSERVED'
  flag=workshop('POST','/api/features/workshop_flags/decisions',dict(request_key='app-flag',incident_id=match['incident_id'],expected_version=0,action='ok'))
  correction=workshop('POST','/api/features/workshop_flags/corrections',dict(request_key='app-correct',incident_id=match['incident_id'],expected_version=1,supersedes=flag['decision']['decision_ref'],reason='synthetic correction'))
  assert len(correction['history'])==2 and correction['current']['action']=='correct'
  restored, restored_cleanup=build_workshop(core_host=r.core.services,profile_host=app.services['mimi_profiles'],
     native=native,scope=('owner','default'),workspace=root/'workspace',repo_id='fixture',state_dir=root,
     execution_profiles={'inherit':{'source_profile':'default'}},
     acceptance={'base_ref':os.environ['MIMI_FIXTURE_BASE'],'inputs':['sample.txt'],'checks':{'read-check':[sys.executable,'-c',"from pathlib import Path; assert Path('sample.txt').read_text().strip() == 'controlled local data'"]}},
     delivery={'git_dir':str(root/'target.git'),'target_ref':'refs/heads/main'})
  app.services.update(restored['services']);app.services['org_formal']=restored['registry']
  from urllib.parse import quote
  history=workshop('GET','/api/features/workshop_flags/decisions?incident_id='+quote(match['incident_id'],safe=''))
  assert len(history['history'])==2 and history['current']['action']=='correct'
  assert workshop('POST','/api/features/workshop_deliver/reconcile',delivery)['delivered'] is True
  restored_cleanup()
  snap=workshop('GET','/api/features/workshop_redo/tasks')
  hold=workshop('POST','/api/features/workshop_hold_stop/hold',dict(repo_id='fixture',task_id=tid,expected_revision=snap['revision'],request_key='hold',reason='controlled pause'))
  assert hold['admission_held'] is True
  snap=workshop('GET','/api/features/workshop_redo/tasks')
  resume=workshop('POST','/api/features/workshop_hold_stop/resume',dict(repo_id='fixture',task_id=tid,expected_revision=snap['revision'],request_key='resume-hold'))
  assert resume['admission_held'] is False
  snap=workshop('GET','/api/features/workshop_redo/tasks')
  inspection=workshop('POST','/api/features/workshop_hold_stop/inspect',dict(repo_id='fixture',task_id=tid,attempt_id=aid,expected_revision=snap['revision'],request_key='inspect'))
  assert inspection['attempts'][0]['quiet'] is True
  released=workshop('POST','/api/features/workshop_hold_stop/release',dict(repo_id='fixture',task_id=tid,attempt_id=aid,expected_revision=inspection['revision'],request_key='release'))
  assert released['claims_released'] is True
  snap=workshop('GET','/api/features/workshop_redo/tasks')
  redo=dict(task_id=tid,attempt_id=aid,expected_version=snap['revision'],request_key='app-redo')
  for _ in range(120):
   redo_out=workshop('POST','/api/features/workshop_redo/redo',redo)
   if redo_out['status']=='started':break
   time.sleep(.1)
  assert redo_out['status']=='started',('REDO_NOT_OBSERVED',redo_out.get('status'))
  next_aid=redo_out['attempt_id']; snap=workshop('GET','/api/features/workshop_redo/tasks')
  stopped=workshop('POST','/api/features/workshop_hold_stop/stop',dict(repo_id='fixture',task_id=tid,attempt_id=next_aid,expected_revision=snap['revision'],request_key='app-stop'))
  assert stopped['state']=='STOP_REQUESTED' and stopped['confirmed'] is False
  for retry in range(20):
   snap=workshop('GET','/api/features/workshop_redo/tasks')
   try:
    resumed=workshop('POST','/api/features/workshop_hold_stop/resume',dict(repo_id='fixture',task_id=tid,expected_revision=snap['revision'],request_key='app-resume-'+str(retry)))
    break
   except urllib.error.HTTPError as err:
    error=json.loads(err.read()).get('error',{})
    if err.code!=409 or error.get('code')!='STALE_STATE':raise AssertionError(('RESUME_ERROR',err.code,error.get('code'),error.get('message')))
  else:raise AssertionError('RESUME_REPEATED_STALE')
  assert resumed['state']=='RESUME_REQUESTED'
  for _ in range(160):
   resumed_snapshot=workshop('GET','/api/features/workshop_redo/tasks')
   old=next((x for x in resumed_snapshot['attempts'] if x['attempt_id']==next_aid),None)
   current_task=next(x for x in resumed_snapshot['tasks'] if x['spec']['task_id']==tid)
   successor=current_task.get('current_attempt_id')
   if old and old.get('quiet') is True and successor and successor != next_aid and any(e.get('attempt_id')==successor and e.get('event_type')=='execution_started' for e in resumed_snapshot['events']):break
   time.sleep(.1)
  else:raise AssertionError('RESUME_SUCCESSOR_OR_QUIET_NOT_OBSERVED')
  assert isinstance(workshop('GET','/api/features/workshop_flags/incidents')['incidents'],list)
  print('WORKSHOP_CONTROLLED_APP_COLLECT_ACCEPT_DELIVERY_HOLD_PASS',flush=True)
"""
            script=script.replace("  print('DURABLE RESULT',len(results),flush=True)",extra+"\n  print('DURABLE RESULT',len(results),flush=True)")
            env=dict(os.environ,MIMI_PROBE_ROOT=str(root),MIMI_FIXTURE_BASE=base,PYTHONDONTWRITEBYTECODE='1')
            run=subprocess.run([sys.executable,'-c',script],env=env,capture_output=True,text=True,timeout=120)
            self.assertEqual(run.returncode,0,run.stdout[-4000:]+'\n'+run.stderr[-4000:])
            self.assertIn('WORKSHOP_CONTROLLED_APP_COLLECT_ACCEPT_DELIVERY_HOLD_PASS',run.stdout)
