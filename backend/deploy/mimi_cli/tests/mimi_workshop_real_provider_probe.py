"""Isolated real-provider probe. Reports status only; never prints provider text or secrets."""
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time
import traceback
import urllib.request

from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
from deploy.mimi_cli.mimi_workshop import build
from server.app import create_server


def main():
    fixture=Path(os.environ['MIMI_KERNEL_FIXTURE']).resolve(strict=True)
    source=json.loads(Path(os.environ['MIMI_REAL_PROVIDER_CONFIG']).read_text())
    with tempfile.TemporaryDirectory(prefix='mwr-',dir='/tmp') as temp:
        root=Path(temp).resolve(); root.chmod(0o700)
        for name in ('kernel','native-tools'): (root/name).symlink_to(fixture/name,target_is_directory=True)
        auth=root/'authority'; auth.mkdir(mode=0o700)
        for name in ('issuer.key','local-password','native-bearer'):
            f=auth/name; f.write_text(secrets.token_urlsafe(48)); f.chmod(0o600)
        workspace=root/'workspace'; workspace.mkdir(); (workspace/'base.txt').write_text('synthetic\n')
        subprocess.run(['git','init','-q','-b','main',str(workspace)],check=True)
        subprocess.run(['git','-C',str(workspace),'add','base.txt'],check=True)
        subprocess.run(['git','-C',str(workspace),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture'],check=True)
        base=subprocess.run(['git','-C',str(workspace),'rev-parse','HEAD'],check=True,stdout=subprocess.PIPE,text=True).stdout.strip()
        bare=root/'target.git';subprocess.run(['git','clone','-q','--bare',str(workspace),str(bare)],check=True)
        (workspace/'sample.txt').write_text('1\n2\n3\n')
        subprocess.run(['git','-C',str(workspace),'add','sample.txt'],check=True)
        subprocess.run(['git','-C',str(workspace),'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','candidate'],check=True)
        subprocess.run(['git','-C',str(workspace),'push','-q',str(bare),'HEAD:refs/heads/staging'],check=True)
        home=root/'hermes-home'; home.mkdir(mode=0o700)
        (home/'config.yaml').write_text('security:\n  fake_ip_ranges: [198.18.0.0/16]\n')
        config=root/'config.json'
        config.write_text(json.dumps(dict(version=1,kernel_commit='c07501ec411b5364e5b12b7258c25a6a4c758545',
            model=source['model'],provider=source['provider'],provider_key_file=source['provider_key_file'],
            workspace=str(workspace),ai_daily_feed='disabled'))); config.chmod(0o600)
        frontend=Path(os.environ.get('MIMI_FRONTEND_ROOT',str(Path(os.getcwd())/'frontend')))
        setup=root/'mimi-setup.json'; setup.write_text(json.dumps({'version':1,'kernel_commit':'c07501ec411b5364e5b12b7258c25a6a4c758545','frontend_root':str(frontend)}));setup.chmod(0o600)
        runtime=ProductRuntime(root,frontend,config)
        result={'provider':source['provider'],'model':source['model'],'category':'actual-provider-synthetic-local-task'}
        server=thread=None
        try:
            result['phase']='runtime_start'
            app=runtime.start()
            result['phase']='workshop_mount'
            opts,cleanup=build(core_host=runtime.core.services,profile_host=app.services['mimi_profiles'],
                native=runtime.kernel.runner._mimi_orchestration.runtime,scope=('owner','default'),workspace=workspace,
                repo_id='fixture',state_dir=root,execution_profiles={'inherit':{'source_profile':'default'}},
                acceptance={'base_ref':base,'inputs':['sample.txt'],'checks':{'synthetic-check':['/bin/cat','sample.txt']}},
                delivery={'git_dir':str(bare),'target_ref':'refs/heads/main'})
            app.services.update(opts['services']);app.services['org_formal']=opts['registry']
            server=create_server(app,port=0);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            result['phase']='local_login'
            url='http://127.0.0.1:'+str(server.server_port)
            def call(path,data=None,cookie=None,timeout=30):
                req=urllib.request.Request(url+path,data=json.dumps(data).encode() if data is not None else None,
                    headers={'Content-Type':'application/json','Origin':url,**({'Cookie':cookie} if cookie else {})})
                return urllib.request.urlopen(req,timeout=timeout)
            with call('/api/local-login',{'password':(auth/'local-password').read_text()}) as res: cookie=res.headers['Set-Cookie'].split(';')[0]
            with call('/api/features/mimi_profiles/mimi/sessions',{'request_key':'probe','title':'Synthetic local read'},cookie) as res: sid=json.load(res)['session']['id']
            result['phase']='provider_turn'
            arithmetic=os.environ.get('MIMI_PROBE_KIND')=='synthetic-calculation'
            expected='TOTAL: 39' if arithmetic else 'SUM: 6'
            result['task_kind']='synthetic-calculation' if arithmetic else 'synthetic-file-read'
            goal=('根据本地合成采购表计算总价：3件每件7元，2件每件9元。无需工具、网络或文件。只返回 TOTAL: 后跟一个空格和计算结果，不添加其他字符。'
                  if arithmetic else '只读工作区 sample.txt，计算每行数字之和。只返回 SUM: 6，不要联网、发消息或修改文件。')
            prompt=('请实际调用 mimi_submit_plan 委派一个本地子任务，节点 goal 使用以下原文，不要把验收答案写进 goal。子任务目标：'+goal+
                    ' 节点使用 node_key=read，execution_profile_ref=inherit，environment_ref=work，resource_claims={"cpu":1}，context_refs=[]，'
                    'result_rule={"kind":"native_check","name":"native_summary_equals","expected":"'+expected+'"}，edges=[]。')
            with call('/api/features/target_role/sessions/'+sid+'/chat/stream',{'message':prompt},cookie,timeout=150) as res:
                raw=res.read(); result['provider_http_status']=res.status; result['provider_stream_completed']=b'run.completed' in raw
            native=runtime.kernel.runner._mimi_orchestration.runtime
            result['phase']='native_result_readback'
            for _ in range(120):
                with native.store.lock:
                    tasks=native.store.all('tasks'); attempts=native.store.all('attempts'); outcomes=native.store.all('results'); events=native.store.all('events')
                if outcomes: break
                time.sleep(.5)
            result.update(task_count=len(tasks),attempt_count=len(attempts),result_count=len(outcomes),
                finished_event_count=sum(e.get('kind')=='execution_finished' for e in events),
                verified_count=sum(o.get('valid') is True and o.get('verified') is True for o in outcomes),
                quiet_count=sum(a.get('quiet') is True for a in attempts),
                task_dispositions=[t.get('disposition') for t in tasks],waiting_reasons=[t.get('waiting_reason') for t in tasks],
                expected_value_in_child_goal=[('39' in str(t.get('goal',''))) for t in tasks] if arithmetic else [],
                native_receipt_summary_exact=sum(any(row.get('summary')==expected for row in ((e.get('receipt') or {}).get('results') or []) if isinstance(row,dict)) for e in events if e.get('kind')=='execution_finished'))
            with sqlite3.connect(root/'hermes-home/state.db') as db:
                tool_text=[str(row[0] or '') for row in db.execute("select content from messages where role='tool'")]
            result['synthetic_file_content_observed_in_tool_result']=any('1\n2\n3' in item for item in tool_text)
            result['native_effect_replay_observed']=any('NATIVE_EFFECT_REPLAY' in item for item in tool_text)
            with call('/api/features/workshop_redo/tasks',cookie=cookie) as res:
                snapshot=json.load(res); result['workshop_visible_task_count']=len(snapshot['tasks'])
            if snapshot['tasks'] and snapshot['tasks'][0].get('current_attempt_id'):
                target=snapshot['tasks'][0]
                body={'task_id':target['spec']['task_id'],'attempt_id':target['current_attempt_id'],
                      'expected_version':snapshot['revision'],'request_key':'real-provider-collect'}
                try:
                    with call('/api/features/workshop_redo/collect',body,cookie) as res: receipt=json.load(res)
                    result['collect_status']=receipt.get('status')
                    result['collect_verification']=(receipt.get('result') or {}).get('verification')
                    if result['collect_verification']=='verified':
                        result['journey_step']='acceptance'
                        with call('/api/features/workshop_accept/current?task_id='+body['task_id'],cookie=cookie) as res: view=json.load(res)
                        accept={k:view[k] for k in ('task_id','attempt_id','expected_revision','base_sha','candidate_sha','acceptance_refs')};accept['request_key']='real-accept'
                        with call('/api/features/workshop_accept/dispatch',accept,cookie) as res: checked=json.load(res)
                        result['acceptance_state']=checked.get('state');result['acceptance_passed']=checked.get('accepted') is True
                        result['journey_step']='delivery_preview'
                        with call('/api/features/workshop_deliver/preview',{'task_id':body['task_id']},cookie) as res: preview=json.load(res)
                        result['delivery_preview_configured']=preview.get('configured') is True
                        with call('/api/features/workshop_deliver/binding?task_id='+body['task_id'],cookie=cookie) as res: binding=json.load(res)
                        operation={k:binding[k] for k in ('task_id','request_key','run_id','op_id','target_ref','action_ref','expected_target_version')}
                        result['journey_step']='delivery_execute'
                        with call('/api/features/workshop_deliver/execute',operation,cookie) as res: delivered=json.load(res)
                        with call('/api/features/workshop_deliver/reconcile',operation,cookie) as res: readback=json.load(res)
                        result['isolated_bare_delivery_succeeded']=delivered.get('delivered') is True
                        result['isolated_bare_delivery_readback']=readback.get('delivered') is True
                        result['journey_step']='complete'
                except Exception as exc:
                    result['collect_error_type']=type(exc).__name__
            cleanup()
            result['phase']='complete'
        except Exception as exc:
            result['error_type']=type(exc).__name__
            frame=traceback.extract_tb(exc.__traceback__)[-1]
            result['error_location']=Path(frame.filename).name+':'+str(frame.lineno)+':'+frame.name
            if isinstance(exc,FileNotFoundError) and exc.filename: result['missing_basename']=Path(exc.filename).name
        finally:
            if server: server.shutdown();server.server_close();thread.join(5)
            runtime.close()
        return result


if __name__=='__main__':
    print('SANITIZED_RESULT '+json.dumps(main(),sort_keys=True),flush=True)
