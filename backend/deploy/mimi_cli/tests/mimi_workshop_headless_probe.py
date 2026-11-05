"""Full workspace headless probe; controlled model and isolated local Git only."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from test_mimi_product_runtime import _FIRST_PROBE

OWNER=Path('/Users/jeonchoi/Documents/Codex/2026-11-05/mac-1-2-core-hermes-3/work')
HERE=Path.cwd()
FRONTEND=OWNER/'candidate/frontend'
RUNTIME=OWNER/'runtime-compose/backend'
KERNEL=Path('/tmp/mimi-positive-setup-2')
OUT=HERE/'.local'


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    with tempfile.TemporaryDirectory(prefix='mimi-wh-ui-',dir='/tmp') as temp:
        root=Path(temp).resolve(); root.chmod(0o700); backend=root/'backend'
        shutil.copytree(RUNTIME,backend,symlinks=True)
        frontend=root/'frontend';shutil.copytree(FRONTEND,frontend,symlinks=True)
        owned=['web/features/workshop_'+x+'/feature.js' for x in ('hold_stop','redo','accept','deliver','flags')]
        owned += ['web/shared/workshop/'+x+'.js' for x in ('tasks','workers','monitor','collect')]
        owned += ['server/features/workshop_hold_stop/feature.py','server/features/workshop_redo/feature.py']
        for name in owned:shutil.copy2(HERE/'frontend'/name,frontend/name)
        action=frontend/'web/shell/action-map.js';text=action.read_text()
        for before,after in [("pkg:['workshop_hold_stop']","pkg:['workshop_hold_stop','workshop_flags']"),
            ("tdetail:['workshop_hold_stop','workshop_redo']","tdetail:['workshop_hold_stop','workshop_redo','workshop_accept','workshop_deliver']"),
            ("workers:['workshop_hold_stop']","workers:['workshop_hold_stop','workshop_flags']"),
            ("worker:['workshop_hold_stop']","worker:['workshop_hold_stop','workshop_flags']")]:
            assert text.count(before)==1; text=text.replace(before,after,1)
        action.write_text(text)
        for name in ('mimi_workshop.py','mimi_workshop_acceptance.py','mimi_workshop_delivery.py','mimi_workshop_flags.py'):
            shutil.copy2(HERE/'backend/deploy/mimi_cli'/name,backend/'deploy/mimi_cli'/name)
        shutil.copy2(HERE/'backend/deploy/hermes/plugins/mimi_orchestration/runtime.py',backend/'deploy/hermes/plugins/mimi_orchestration/runtime.py')
        bridge=backend/'deploy/hermes/plugins/mimi_orchestration/native_bridge.py'
        assert digest(bridge)=='c500025dfab858fd27cf62c57e624a26d5240c09563ab48dfc1ff50e5f922e3c'
        state=root/'state';state.mkdir(mode=0o700); workspace=state/'workspace';workspace.mkdir()
        subprocess.run(['git','init','-q','-b','main',str(workspace)],check=True)
        def git(*args): return subprocess.run(['git','-C',str(workspace),*args],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True).stdout.strip()
        (workspace/'base.txt').write_text('synthetic base\n');git('add','base.txt')
        git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','base')
        base=git('rev-parse','HEAD');bare=state/'target.git'
        subprocess.run(['git','clone','-q','--bare',str(workspace),str(bare)],check=True)
        (workspace/'sample.txt').write_text('synthetic content\n');git('add','sample.txt')
        git('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-qm','candidate')
        candidate=git('rev-parse','HEAD');git('push','-q',str(bare),'HEAD:refs/heads/staging')
        for name in ('kernel','native-tools'): (state/name).symlink_to(KERNEL/name,target_is_directory=True)
        auth=state/'authority';auth.mkdir(mode=0o700)
        for name in ('issuer.key','local-password','native-bearer'):
            path=auth/name;path.write_text('synthetic-'+name+'-'+'x'*40);path.chmod(0o600)
        setup=state/'mimi-setup.json';setup.write_text(json.dumps({'version':1,'kernel_commit':'c07501ec411b5364e5b12b7258c25a6a4c758545','frontend_root':str(frontend)}));setup.chmod(0o600)
        config=state/'workshop-config.json';config.write_text(json.dumps({'version':1,'repo_id':'synthetic-repo',
            'acceptance':{'base_ref':base,'inputs':['sample.txt'],'checks':{'synthetic-check':['/usr/bin/true']}},
            'delivery':{'git_dir':str(bare),'target_ref':'refs/heads/main'}}));config.chmod(0o600)
        script=_FIRST_PROBE.replace('workspace=str(root),','workspace=str(root/"workspace"),')
        script=script.replace("pathlib.Path(os.getcwd())/'frontend'", "pathlib.Path(os.environ['MIMI_FRONTEND'])")
        inject=r'''
  from playwright.sync_api import sync_playwright
  import time
  evidence={'kind':'actual-full-workspace-headless-controlled-model','checks':[], 'failures':[]}
  def mark(name,ok,details=None):
   entry={'name':name,'pass':bool(ok)}
   if details is not None:entry['details']=details
   evidence['checks'].append(entry)
   if not ok:evidence['failures'].append(name)
  with sync_playwright() as pw:
   browser=pw.chromium.launch(executable_path='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless=True,args=['--disable-background-networking','--disable-extensions','--no-first-run'])
   page=browser.new_page(viewport={'width':1440,'height':1000})
   try:
    page.goto(url+'/login',wait_until='domcontentloaded');page.locator('#password').fill(password);page.locator('button').click()
    page.wait_for_function("window.ui26?.ready === true",timeout=30000)
    page.wait_for_timeout(1000)
    page.screenshot(path=os.environ['MIMI_SCREEN_START'],full_page=True)
    mark('actual main workspace loaded',page.locator('#thread').count()>0 and page.locator('#list').count()>0)
    mark('browser fixture mode is false',page.evaluate('window.ui26.ctx.fixture') is False)
    if page.locator('#mimi-overview[open] #overview-enter').count():page.locator('#overview-enter').click()
    setup=app.services['workshop_setup'];mark('runtime mount configured',setup.get('configured') is True and setup.get('repo_id')=='synthetic-repo' and setup.get('native_hold_available') is True and setup.get('native_recheck_available') is True,setup)
    snapshot=workshop_get('/api/features/workshop_redo/tasks')
    task=next(t for t in snapshot['tasks'] if t['spec']['task_id']!=incident_tid);tid=task['spec']['task_id'];aid=task['current_attempt_id']
    mark('native task attempt result exists',bool(aid) and any(a['attempt_id']==aid and a.get('result_refs') for a in snapshot['attempts']))
    mark('native flags incident exists in API',any(x.get('task_id')==incident_tid for x in workshop_get('/api/features/workshop_flags/incidents')['incidents']))
    tile=page.locator('#list .rs-tile[data-act="view"][data-id="c0"]')
    if tile.count()==0: tile=page.locator('#list .rs-tile[data-act="view"][data-id="g1"]')
    tile.first.click();page.wait_for_timeout(500)
    c0=page.locator('#list [data-act="view"][data-id="c0"]')
    if c0.count():c0.first.click()
    page.wait_for_timeout(1000)
    detail=page.locator('[data-act="tdetail"][data-id="'+tid+'"]')
    mark('native task rendered in real workspace',detail.count()>0,{'task_button_count':detail.count()})
    if detail.count()==0: raise RuntimeError('NATIVE_TASK_NOT_RENDERED')
    detail.first.click();page.wait_for_timeout(800)
    page.screenshot(path=os.environ['MIMI_SCREEN_TASK'],full_page=True)
    mark('task detail displays native attempt',aid in page.locator('#p-body').inner_text())
    editor=page.locator('#p-body [data-workshop-u18] [data-redo-editor]')
    if editor.count():
     editor.locator('summary').click();editor.locator('[data-redo-goal]').fill('synthetic draft remains')
     page.wait_for_timeout(4600)
     mark('open task draft survives observation refresh',page.locator('#p-body [data-workshop-u18] [data-redo-goal]').input_value()=='synthetic draft remains')
    collect=page.locator('#p-body [data-act="task"][data-v="collect"][data-id="'+tid+'"]')
    mark('collect button visible',collect.count()==1,{'count':collect.count()})
    if not collect.count():raise RuntimeError('COLLECT_BUTTON_MISSING')
    with page.expect_response(lambda res:'/api/features/workshop_redo/collect' in res.url,timeout=15000) as collected_response:collect.first.click()
    collected=collected_response.value.json();collect_details={'status':collected_response.value.status,'result_status':collected.get('status'),'error':collected.get('error'),
      'request_expected_version':collected_response.value.request.post_data_json.get('expected_version'),
      'observed_revision_after':workshop_get('/api/features/workshop_redo/tasks')['revision']}
    if collected_response.value.status==409 and collected.get('error',{}).get('code')=='STALE_STATE':
     page.wait_for_timeout(400)
     collect=page.locator('#p-body [data-act="task"][data-v="collect"][data-id="'+tid+'"]')
     with page.expect_response(lambda res:'/api/features/workshop_redo/collect' in res.url,timeout=15000) as retry_response:collect.first.click()
     collected=retry_response.value.json();collect_details['retry_status']=retry_response.value.status;collect_details['retry_error']=collected.get('error');collect_details['result_status']=collected.get('status');collect_details['retry_expected_version']=retry_response.value.request.post_data_json.get('expected_version');collect_details['retry_observed_revision_after']=workshop_get('/api/features/workshop_redo/tasks')['revision']
     collect_status=retry_response.value.status
    else:collect_status=collected_response.value.status
    mark('collect actual browser request',collect_status==200 and collected.get('status')=='collected' and collected.get('result',{}).get('verification')=='verified',collect_details)
    if collect_status==200 and collected.get('status')=='collected':
     page.wait_for_timeout(200);mark('collection copy avoids undefined', 'undefined' not in page.locator('body').inner_text())
    page.wait_for_timeout(700)
    acceptance=page.locator('[data-workshop-accept] [data-act="task"][data-v="accept"][data-id="'+tid+'"]')
    mark('acceptance button visible',acceptance.count()>0,{'mounted':page.evaluate("window.ui26?.mounted"),'panel_text':page.locator('#p-body').inner_text()[-1200:]})
    if acceptance.count():
     with page.expect_response(lambda res:'/api/features/workshop_accept/dispatch' in res.url,timeout=30000) as accept_response:acceptance.first.click()
     accepted=accept_response.value.json();mark('acceptance real button request',accept_response.value.status==200 and accepted.get('accepted') is True,{'status':accept_response.value.status,'state':accepted.get('state')})
     page.wait_for_timeout(800)
     panel=page.locator('#p-body').inner_text();mark('acceptance evidence rendered','验收通过' in panel and 'synthetic-check' in panel,{'acceptance_text':panel[-1200:]})
     page.screenshot(path=os.environ['MIMI_SCREEN_ACCEPT'],full_page=True)
    loader=page.locator('[data-act="delivery-load"][data-id="'+tid+'"]')
    if loader.count():loader.first.click();page.wait_for_timeout(800)
    preview_button=page.locator('[data-u20-delivery] [data-act="delivery-preview"][data-id="'+tid+'"]')
    mark('delivery preview button visible',preview_button.count()>0)
    if preview_button.count():
     with page.expect_response(lambda res:'/api/features/workshop_deliver/preview' in res.url,timeout=30000) as preview_response:preview_button.first.click()
     pv=preview_response.value.json();mark('delivery preview actual button',preview_response.value.status==200 and pv.get('candidate_sha')==os.environ['MIMI_EXPECTED_SHA'] and pv.get('observed_version')==os.environ['MIMI_BASE_SHA'] and pv.get('target_ref')=='refs/heads/main',{'status':preview_response.value.status})
    execute=page.locator('[data-u20-delivery] [data-act="task"][data-v="deliver"][data-id="'+tid+'"]')
    mark('delivery button visible',execute.count()>0,{'mounted':page.evaluate("window.ui26?.mounted")})
    if execute.count():
     with page.expect_response(lambda res:'/api/features/workshop_deliver/execute' in res.url,timeout=30000) as delivery_response:execute.first.click()
     delivery=delivery_response.value.json();mark('delivery actual button',delivery_response.value.status==200 and delivery.get('delivered') is True,{'status':delivery_response.value.status,'state':delivery.get('state')})
     page.wait_for_timeout(500)
     query=page.locator('[data-u20-delivery] [data-act="delivery-query"][data-id="'+tid+'"]')
     if query.count():
      with page.expect_response(lambda res:'/api/features/workshop_deliver/reconcile' in res.url,timeout=30000) as reconcile_response:query.first.click()
      receipt=reconcile_response.value.json();mark('delivery reconcile actual button',reconcile_response.value.status==200 and receipt.get('delivered') is True,{'status':reconcile_response.value.status,'state':receipt.get('state')})
      page.reload(wait_until='domcontentloaded');page.wait_for_function('window.ui26?.ready === true',timeout=30000)
      if page.locator('#mimi-overview[open] #overview-enter').count():page.locator('#overview-enter').click()
      page.locator('#list .rs-tile[data-act="view"][data-id="c0"]').first.click();page.wait_for_timeout(600)
      page.locator('[data-act="tdetail"][data-id="'+tid+'"]').first.click();page.wait_for_timeout(1000)
      mark('delivery receipt survives actual page reload','已交付' in page.locator('#p-body').inner_text(),{'text':page.locator('#p-body').inner_text()[-700:]})
    workers=page.locator('#list [data-act="workers"]')
    if workers.count():
     workers.first.click();page.wait_for_timeout(600)
     repo_field=page.locator('[data-u17-repo]')
     if repo_field.count():
      repo_field.first.fill('synthetic-repo')
      refresh=page.locator('[data-u17] [data-act="workshop:refresh"]')
      if refresh.count():refresh.first.click();page.wait_for_timeout(900)
     mark('worker panel shows actual task',tid in page.locator('#p-body').inner_text(),{'panel_text':page.locator('#p-body').inner_text()[-1400:]})
     mark('configured repo identifier visible after load','synthetic-repo' in page.locator('#p-body').inner_text())
     mark('native flags incident visible in UI',incident_tid in page.locator('#p-body').inner_text() and '结果未验证' in page.locator('#p-body').inner_text(),{'flags_mounted':'workshop_flags' in (page.evaluate("window.ui26?.mounted") or [])})
     page.screenshot(path=os.environ['MIMI_SCREEN_DELIVER'],full_page=True)
     page.locator('#overview-entry').click();page.locator('#overview-language').click();page.locator('#overview-enter').click();page.wait_for_timeout(400)
     en=page.locator('#p-body').inner_text();mark('critical workshop states render in English','Result unverified' in en and 'quiet confirmed' in en.lower() and 'Workshop: synthetic-repo' in en,{'text':en[:600]})
     page.locator('#overview-entry').click();page.locator('#overview-language').click();page.locator('#overview-enter').click();page.wait_for_timeout(400)
     package=page.locator('#p-body [data-act="pkg"][data-id="'+tid+'"]')
     if package.count():package.first.click();page.wait_for_timeout(300)
     worker=page.locator('#p-body [data-act="worker"][data-id="'+aid+'"]')
     if worker.count():
      worker.first.click();page.wait_for_timeout(600)
      mark('worker detail shows real attempt',aid in page.locator('#p-body').inner_text(),{'text':page.locator('#p-body').inner_text()[-900:]})
      inspect=page.locator('#p-body [data-act="workshop:inspect"][data-id="'+aid+'"]')
      if inspect.count():
       with page.expect_response(lambda res:'/api/features/workshop_hold_stop/inspect' in res.url,timeout=15000) as inspect_response:inspect.first.click()
       observed_inspect=inspect_response.value.json()
       mark('inspect actual button request',inspect_response.value.status==200,{'status':inspect_response.value.status,'snapshot_source':observed_inspect.get('source')})
       page.wait_for_timeout(500)
      stop=page.locator('#p-body [data-act="wstop"][data-id="'+aid+'"]')
      if stop.count():
       stop_attempts=[]
       for attempt in range(3):
        stop=page.locator('#p-body [data-act="wstop"][data-id="'+aid+'"]')
        with page.expect_response(lambda res:'/api/features/workshop_hold_stop/stop' in res.url,timeout=15000) as stop_response:stop.first.click()
        stopped=stop_response.value.json();stop_attempts.append({'status':stop_response.value.status,'state':stopped.get('state'),'confirmed':stopped.get('confirmed'),'error':stopped.get('error')})
        if stop_response.value.status==200 or stopped.get('error',{}).get('code')!='STALE_STATE':break
        page.wait_for_timeout(300)
        inspect=page.locator('#p-body [data-act="workshop:inspect"][data-id="'+aid+'"]')
        if inspect.count():
         with page.expect_response(lambda res:'/api/features/workshop_hold_stop/inspect' in res.url,timeout=15000):inspect.first.click()
         page.wait_for_timeout(200)
       mark('stop button retains request vs exit distinction',stop_response.value.status==200 and stopped.get('state')=='STOP_REQUESTED' and stopped.get('confirmed') is False,
            {'attempts':stop_attempts})
       page.wait_for_timeout(500)
       mark('stop-request status rendered', '停止请求已记录' in page.locator('#p-body').inner_text(),{'text':page.locator('#p-body').inner_text()[:500]})
       page.locator('#overview-entry').click();page.locator('#overview-language').click();page.locator('#overview-enter').click();page.wait_for_timeout(300)
       mark('stop-request state renders in English','Stop requested' in page.locator('#p-body').inner_text())
       page.locator('#overview-entry').click();page.locator('#overview-language').click();page.locator('#overview-enter').click();page.wait_for_timeout(300)
      page.screenshot(path=os.environ['MIMI_SCREEN_WORKER'],full_page=True)
     tile=page.locator('#list .rs-tile[data-act="view"][data-id="c0"]')
     if tile.count():
      tile.first.click();page.wait_for_timeout(500)
      task_button=page.locator('[data-act="tdetail"][data-id="'+tid+'"]')
      if task_button.count():task_button.first.click();page.wait_for_timeout(500)
      hold=page.locator('#p-body [data-act="hold"][data-id="'+tid+'"]')
      mark('hold button visible in task detail',hold.count()>0)
      if hold.count():
       with page.expect_response(lambda res:'/api/features/workshop_hold_stop/hold' in res.url,timeout=15000) as hold_response:hold.first.click()
       held=hold_response.value.json();mark('hold actual button request',hold_response.value.status==200 and held.get('admission_held') is True,{'status':hold_response.value.status,'state':held.get('state'),'error':held.get('error')})
       page.wait_for_timeout(500)
       mark('held state visible without pretending stop','阻止再次调度' in page.locator('#p-body').inner_text(),{'text':page.locator('#p-body').inner_text()[-800:]})
       page.screenshot(path=os.environ['MIMI_SCREEN_HOLD'],full_page=True)
       page.locator('#overview-entry').click();page.locator('#overview-language').click();page.locator('#overview-enter').click();page.wait_for_timeout(300)
       mark('hold state renders in English','Prevents redispatch' in page.locator('#p-body').inner_text())
       page.locator('#overview-entry').click();page.locator('#overview-language').click();page.locator('#overview-enter').click();page.wait_for_timeout(300)
       resume=page.locator('#p-body [data-act="workshop:resume"][data-id="'+tid+'"]')
       if resume.count():
        with page.expect_response(lambda res:'/api/features/workshop_hold_stop/resume' in res.url,timeout=15000) as resume_response:resume.first.click()
        resumed=resume_response.value.json();mark('release hold actual button',resume_response.value.status==200 and resumed.get('admission_held') is False,{'status':resume_response.value.status,'state':resumed.get('state'),'error':resumed.get('error')})
    page.screenshot(path=os.environ['MIMI_SCREEN_FINAL'],full_page=True)
   except Exception as exc:
    evidence['failures'].append('probe_incomplete')
    evidence['probe_error_type']=type(exc).__name__;evidence['probe_error']=str(exc)[:350]
    try:page.screenshot(path=os.environ['MIMI_SCREEN_FAILURE'],full_page=True)
    except Exception:pass
   finally:
    browser.close()
  pathlib.Path(os.environ['MIMI_BROWSER_RESULT']).write_text(json.dumps(evidence,ensure_ascii=False,indent=2))
  print('HEADLESS_PROBE_COMPLETED',flush=True)
'''
        prefix=r'''
  def workshop_get(path):
   with urllib.request.urlopen(urllib.request.Request(url+path,headers={'Cookie':cookie}),timeout=30) as response:return json.load(response)
  native=r.kernel.runner._mimi_orchestration.runtime
  with native.store.lock: original=native.store.all('tasks')[0]
  task_ctx=dict(principal_ref=original['principal_ref'],scope_ref=original['scope_ref'],origin_event_id='headless-synthetic-incident',writer_epoch=native.writer_epoch,ui26_turn_ref=original['ui26_turn_ref'])
  node=dict(node_key='incident',goal='Return child fixture result',context_refs=[],result_rule={'kind':'native_check','name':'native_summary_equals','expected':'different-marker'},execution_profile_ref='inherit',environment_ref='work',resource_claims={'cpu':1})
  async def submit_incident():return native.submit_plan(task_ctx,'headless-incident',1,[node],[])
  created=r._async(submit_incident());assert created['outcome']=='ACCEPTED';incident_tid=created['refs']['incident']
  for _ in range(150):
   observed=workshop_get('/api/features/workshop_flags/incidents')['incidents']
   flag_item=next((x for x in observed if x['task_id']==incident_tid),None)
   if flag_item:break
   time.sleep(.1)
  assert flag_item is not None,'CONTROLLED_NATIVE_INCIDENT_NOT_OBSERVED'
'''
        marker="  print('DURABLE RESULT',len(results),flush=True)"
        assert marker in script
        script=script.replace(marker,prefix+inject+'\n'+marker)
        env=dict(os.environ,MIMI_PROBE_ROOT=str(state),MIMI_FRONTEND=str(frontend),MIMI_EXPECTED_SHA=candidate,MIMI_BASE_SHA=base,PYTHONDONTWRITEBYTECODE='1',
            PYTHONPATH=os.pathsep.join(('/tmp/mimi-native-browser-deps',str(frontend),str(backend),str(backend/'core'))))
        for key,name in [('MIMI_SCREEN_START','start'),('MIMI_SCREEN_TASK','task'),('MIMI_SCREEN_ACCEPT','accept'),('MIMI_SCREEN_DELIVER','deliver'),('MIMI_SCREEN_WORKER','worker'),('MIMI_SCREEN_HOLD','hold'),('MIMI_SCREEN_FINAL','final'),('MIMI_SCREEN_FAILURE','failure')]:env[key]=str(OUT/('workshop-ui-closure-'+name+'.png'))
        env['MIMI_BROWSER_RESULT']=str(OUT/'workshop-ui-closure-result.json')
        sources={'runtime_entry':digest(backend/'deploy/mimi_cli/mimi_product_runtime.py'),
                 'native_runtime':digest(backend/'deploy/hermes/plugins/mimi_orchestration/runtime.py'),
                 'native_bridge':digest(bridge),'frontend_shell':digest(frontend/'index.html'),
                 'frontend_action_map':digest(frontend/'web/shell/action-map.js'),
                 'frontend_tasks':digest(frontend/'web/shared/workshop/tasks.js'),
                 'frontend_workers':digest(frontend/'web/shared/workshop/workers.js'),
                 'frontend_owned':{name:digest(frontend/name) for name in owned},
                 **{name:digest(backend/'deploy/mimi_cli'/name) for name in ('mimi_workshop.py','mimi_workshop_acceptance.py','mimi_workshop_delivery.py','mimi_workshop_flags.py')}}
        (OUT/'workshop-ui-closure-sources.json').write_text(json.dumps(sources,indent=2)+'\n')
        proc=subprocess.run([sys.executable,'-c',script],env=env,capture_output=True,text=True,timeout=160)
        if proc.returncode:
            print('RUNTIME_PROBE_FAILED',proc.returncode,proc.stdout[-2500:],proc.stderr[-2500:]);return 1
        print('HEADLESS_PROBE_COMPLETE',flush=True)
        report=json.loads((OUT/'workshop-ui-closure-result.json').read_text())
        print(json.dumps(report,ensure_ascii=False,indent=2))
        return 1 if report.get('failures') or report.get('probe_error_type') else 0


if __name__=='__main__': raise SystemExit(main())
