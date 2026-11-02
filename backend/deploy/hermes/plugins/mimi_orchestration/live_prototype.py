"""Opt-in paid DS prototype: real native ingress/model/tool calls, never pytest.

The driver sends ordinary MessageEvents and releases bounded test barriers. It
never calls a scheduling command, patches a provider, or supplies model replies.
Bootstrap must set an isolated home/source/workdir and in-memory DS credentials.
"""
import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
import uuid


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workdir',type=Path,required=True)
    parser.add_argument('--max-seconds',type=int,default=600)
    parser.add_argument('--source-head',default='UNKNOWN')
    parser.add_argument('--mode',choices=('minimal','full'),default='minimal')
    args=parser.parse_args()
    root=args.workdir.resolve()
    if root != Path.cwd().resolve() or root.parent not in Path(os.environ['HERMES_HOME']).resolve().parents:
        raise SystemExit('isolated workdir/home relationship required')
    output=os.fdopen(os.dup(1),'w',buffering=1)
    sink=open(os.devnull,'w'); os.dup2(sink.fileno(),1);os.dup2(sink.fileno(),2)
    logging.disable(logging.CRITICAL)
    started=time.monotonic()
    def emit(stage,**fields):
        output.write(json.dumps(dict(stage=stage,elapsed=round(time.monotonic()-started,3),**fields),ensure_ascii=False)+'\n')
    async def run():
        from gateway.config import load_gateway_config,Platform
        from gateway.run import GatewayRunner
        from gateway.session import SessionSource
        from gateway.platforms.event import MessageEvent
        from gateway.session_identity import resolve_identity
        from hermes_cli.plugins import get_plugin_manager
        from hermes_cli.config import load_config_readonly
        from mimi_orchestration.gateway import start_gateway,stop_gateway
        cfg=load_config_readonly()
        nonce=uuid.uuid4().hex[:10]
        expected={k:k+'_OK_'+nonce for k in 'ABCD'}
        expected['A2']='A_UPDATED_'+nonce
        gate=root/'barrier.py'
        if args.mode == 'full': gate.write_text("import pathlib,sys,time\np=pathlib.Path(__file__).parent\nn=sys.argv[1]\n(p/(n+'.entered')).write_text('entered')\nend=time.monotonic()+420\nwhile not (p/('release_'+n)).exists():\n if time.monotonic()>end:raise TimeoutError('bounded isolated barrier')\n time.sleep(.2)\nprint(n+' released; now follow the latest task instruction')\n")
        get_plugin_manager().discover_and_load()
        runner=GatewayRunner(load_gateway_config())
        report={'mode':args.mode,'source_head':args.source_head,'driver_scheduling_calls':0,'provider_mocked':False,
                'capacity':cfg['mimi_orchestration']['resource_capacities']['live-slots'],'configured_main':cfg.get('model',{}).get('default'),
                'configured_provider':cfg.get('model',{}).get('provider'),
                'configured_child':cfg.get('delegation',{}).get('model'),
                'configured_child_provider':cfg.get('delegation',{}).get('provider'),
                'same_host_recovery':False}
        await runner.start()
        service=getattr(runner,'_mimi_orchestration',None)
        if service is None:raise RuntimeError('managed_gateway_not_started')
        emit('gateway_ready',**report)
        def tasks():return service.runtime.store.all('tasks')
        def events():return service.runtime.store.all('events')
        def named(key):return next((t for t in tasks() if t.get('node_key')==key),None)
        def attempt(key):
            task=named(key)
            return service.runtime.store.get('attempts',task['current_attempt']) if task and task.get('current_attempt') else None
        def snapshot():
            return [{'node':t.get('node_key'),'revision':t['revision'],'generation':t['generation'],
                     'disposition':t['disposition'],'waiting_reason':t.get('waiting_reason'),
                     'phase':(service.runtime.store.get('attempts',t['current_attempt']) or {}).get('phase') if t.get('current_attempt') else None}
                    for t in tasks()]
        async def wait(check,label,seconds=90):
            until=min(started+args.max_seconds,time.monotonic()+seconds)
            while time.monotonic()<until:
                found=check()
                if found:return found
                await asyncio.sleep(.25)
            emit('waiting_failed',condition=label,tasks=snapshot())
            raise RuntimeError(label)
        async def message(text,label):
            mid='live-'+label+'-'+uuid.uuid4().hex[:8]
            source=SessionSource(platform=Platform.API_SERVER,chat_id='mimi-ds-isolated',
                user_id='mimi-live-driver',user_name='Isolated acceptance user',message_id=mid)
            # This is the normal adapter ingress identity operation, not a bypass.
            resolve_identity(source,runner=runner)
            event=MessageEvent(text=text,source=source,message_id=mid,internal=False)
            reply=await asyncio.wait_for(runner._handle_message(event),timeout=180)
            emit('user_turn_completed',label=label,reply_present=bool(reply),tasks=snapshot())
        initial=f'''你是这次隔离原型的真实秘秘C0。必须亲自用mimi_submit_plan接单，不要用普通delegate_task，不要自己运行terminal。已有授权profile=inherit，environment=workspace，resource_claims={{"live-slots":1}}。每个节点context_refs=[]，retry_policy_ref="native"。用kind=native_check,name=native_summary_equals,expected=指定输出作明确结果条件。请立即提交初始计划，仅有A/B两个独立节点：
A：让原生worker先用terminal运行 {sys.executable} {gate} A（前台等待，不要background）；工具结束后再根据当时最新任务指令回复，原始准确输出是 {expected['A']}。
B：先用terminal运行 {sys.executable} {gate} B（前台等待，不要background）；结束后准确输出 {expected['B']}。
node_key必须恰好A/B，edges=[]；此时不要创建C。请保存真实task_id并简短回复已接单，不要等待worker、不要轮询，不要虚报完成。这里只能访问隔离工作目录，不发送任何外部业务消息。'''
        try:
            if args.mode == 'minimal':
                prompt=f"""这是已授权的最小真实调度任务。你是秘秘C0，必须真实调用mimi_submit_plan创建A和C，不能自己代答、不能用普通delegate_task、不要用terminal。A目标：只准确回复 {expected['A']}。C目标：只准确回复 {expected['C']}。C依赖A revision1，result_gate=result_verified。节点键恰好A、C；两者execution_profile_ref=inherit、environment_ref=workspace、resource_claims={{"live-slots":1}}、context_refs=[]；各自result_rule为kind=native_check,name=native_summary_equals,expected=自己的上述文本。提交后立即简短回复已接单，不等待、不轮询、不虚报任务完成。"""
                await message(prompt,'minimal-A-to-C')
                await wait(lambda:named('A') and named('C') and all(named(k)['disposition']=='SATISFIED' for k in ('A','C')),
                           'real_A_to_C_completed',150)
                a,c=attempt('A'),attempt('C')
                stream=events()
                finish=next((i for i,e in enumerate(stream) if e['kind']=='execution_finished' and e['attempt_id']==a['attempt_id']),None)
                launch=next((i for i,e in enumerate(stream) if e['kind']=='execution_started' and e['attempt_id']==c['attempt_id']),None)
                if finish is None or launch is None or launch <= finish:raise RuntimeError('C_not_after_A_native_result')
                if not named('C')['dependencies'] or named('C')['dependencies'][0]['task_id']!=named('A')['task_id']:
                    raise RuntimeError('C0_did_not_create_dependency')
                report.update(A_verified=True,C_verified=True,C_automatic_after_A=True,user_messages=1)
                report['observed_child_models']=sorted({r['model'] for e in stream if e['kind']=='execution_finished'
                    for r in e.get('receipt',{}).get('results',[]) if isinstance(r.get('model'),str)})
                emit('minimal_real_trace_pass',tasks=snapshot(),**report)
                return
            await message(initial,'initial-plan')
            await wait(lambda:(root/'A.entered').exists() and (root/'B.entered').exists(),'real_A_B_parallel',120)
            a0,b0=attempt('A'),attempt('B')
            if not a0 or not b0 or a0['quiet'] or b0['quiet']:raise RuntimeError('parallel_native_evidence_missing')
            report['parallel_native']=True
            emit('A_B_running',a_attempt=a0['attempt_id'],b_attempt=b0['attempt_id'])
            await message(f'''新增独立任务D，请用mimi_submit_plan，node_key=D，同一inherit/workspace/live-slots:1，context_refs=[]，结果规则native_summary_equals，expected={expected['D']}；worker直接准确回复该字符串。此时槽满应持久排队。然后用mimi_amend_task修改A（expected_revision=1，稳定message_id="A-requirement-{nonce}"）：保留现有屏障等待及工具，屏障返回后的最终准确答案改为 {expected['A2']}，result_rule.expected也改成相同字符串，kind/name不变。A修改成功成为revision2后，再用mimi_submit_plan新增任务C（node_key=C，同一inherit/workspace/live-slots:1，context_refs=[]），目标是不等待文件、只准确回复 {expected['C']}，结果条件native_summary_equals且expected为该字符串。C的edge上游必须使用A的真实task_id、required_revision=2、result_gate=result_verified。A此刻仍在等待屏障；这是首次创建C，不存在旧C或旧依赖边。请真实调用这些工具后立即回复，不等待worker，不改数据库。''','add-D-amend-A')
            await wait(lambda:named('A') and named('A')['revision']==2,'amendment_persisted')
            d=await wait(lambda:named('D'),'D_persisted')
            if d.get('current_attempt') or d.get('waiting_reason')!='WAIT_RESOURCE':
                await wait(lambda:named('D').get('waiting_reason')=='WAIT_RESOURCE','D_capacity_queue')
            if attempt('D') is not None:raise RuntimeError('D_started_while_capacity_full')
            report['dynamic_D_queued']=True
            c=await wait(lambda:named('C'),'C_revision2_dependency_persisted')
            if c.get('current_attempt') or not any(e.get('task_id')==named('A')['task_id'] and e.get('required_revision')==2 and e.get('result_gate')=='result_verified' for e in c.get('dependencies',[])):
                raise RuntimeError('C0_did_not_declare_A2_dependency_before_release')
            report['C_declared_dependency_revision']=2
            await wait(lambda:any(e['kind']=='input_queued' and e['attempt_id']==a0['attempt_id'] for e in events()),'A_input_queued')
            # A real user amendment is durable; releasing a test barrier is not a scheduler command.
            (root/'release_A').touch()
            await wait(lambda:named('A')['disposition']=='SATISFIED','A_real_updated_result',150)
            included={e['request_trace_id'] for e in events() if e['kind']=='request_included' and e['attempt_id']==a0['attempt_id'] and e.get('basis',{}).get('task_revision')==2 and 'A-requirement-'+nonce in e.get('basis',{}).get('required_input_ids',[])}
            observed={e['request_trace_id'] for e in events() if e['kind']=='step_observed' and e['attempt_id']==a0['attempt_id']}
            report['amended_actual_request_observed']=bool(included&observed)
            if not report['amended_actual_request_observed']:raise RuntimeError('actual_amendment_consumption_missing')
            report['A_result_verified']=True
            # C was first created by the real C0 against A2 while A still ran.
            await wait(lambda:(current:=attempt('C')) is not None and any(e['kind']=='execution_started' and e['attempt_id']==current['attempt_id'] for e in events()),'C_automatic_after_A2_before_B',30)
            if (root/'release_B').exists() or attempt('B')['quiet']:raise RuntimeError('B_not_still_running')
            report['C_started_before_B_finished']=True
            old_epoch=service.runtime.writer_epoch
            bridge=runner._mimi_native_bridge
            await stop_gateway(runner);await start_gateway(runner);service=runner._mimi_orchestration
            report['same_host_recovery']=service.runtime.writer_epoch>old_epoch and runner._mimi_native_bridge is bridge and attempt('B')['attempt_id']==b0['attempt_id'] and attempt('B')['native_ref']==b0['native_ref']
            if not report['same_host_recovery']:raise RuntimeError('live_attempt_recovery_changed_binding')
            (root/'release_B').touch()
            await wait(lambda:all(named(k) and named(k)['disposition']=='SATISFIED' for k in 'ABCD'),'four_real_results',150)
            report['B_not_duplicated']=sum(x['task_id']==named('B')['task_id'] for x in service.runtime.store.all('attempts'))==1
            if not report['B_not_duplicated']:raise RuntimeError('B_duplicate_attempt_after_recovery')
            report['amended_request_trace_ids']=sorted(included&observed)
            emit('full_real_trace_pass',tasks=snapshot(),**report)
        except BaseException as exc:
            emit(args.mode+'_real_trace_incomplete',error_type=type(exc).__name__,
                 condition=str(exc) if type(exc) is RuntimeError and re.fullmatch('[A-Za-z0-9_]+',str(exc)) else None,
                 tasks=snapshot(),**report)
            raise
        finally:
            if args.mode == 'full':
                (root/'release_A').touch();(root/'release_B').touch()
            await stop_gateway(runner)
            # Lifecycle cleanup only: no synthetic user stop or changed result claim.
            for identifier in tuple(runner._mimi_native_bridge.tickets):runner._mimi_native_bridge.stop(identifier)
            await asyncio.wait_for(runner.stop(),timeout=45)
    try:asyncio.run(asyncio.wait_for(run(),args.max_seconds))
    except BaseException as exc:
        emit('driver_exit',error_type=type(exc).__name__,success=False)
        raise SystemExit(1)
    emit('driver_exit',success=True)


if __name__=='__main__':main()
