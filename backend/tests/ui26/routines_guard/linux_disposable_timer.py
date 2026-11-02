"""C0 ONLY: actual isolated Linux --user unit transitions and Core readback.

Not executed by U22. Creates only UUID-named units, removes only those units,
preserves the temporary Core database/results/logs. No production units touched.
Requires an existing user systemd manager and this candidate's Python/Core deps.
The 12s artifact deadline stays bounded; 1ms timer accuracy and zero randomized
delay avoid the manager's default coalescing window for this isolated test.
"""
from pathlib import Path
from datetime import datetime, timezone
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import uuid

BACKEND=Path(__file__).resolve().parents[3]
sys.path[:0]=[str(BACKEND),str(BACKEND/'core')]
from assisthub_core.store import Store
from assisthub_core.ui26_routines import RoutineService
from deploy.hermes.ui26_routines import SystemdTimers,RoutineConsumer
from deploy.hermes.ui26_routines_hook import SourceTimerHook


def main():
    if platform.system()!='Linux':raise SystemExit('C0 Linux target required; no unit command executed')
    if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
        raise SystemExit('STOP_REQUESTED; no unit command executed')
    tag='ui26-u22-disposable-'+uuid.uuid4().hex
    root=Path(tempfile.mkdtemp(prefix=tag+'-')).resolve()
    units=Path.home()/'.config/systemd/user';units.mkdir(parents=True,exist_ok=True)
    timer_file,service_file=units/(tag+'.timer'),units/(tag+'.service')
    if timer_file.exists() or service_file.exists():raise RuntimeError('Refuse existing unit')
    records=[]
    created=[]
    def run(args,**kwargs):
        check=kwargs.pop('check',False)
        try:
            reply=subprocess.run(args,check=False,**kwargs)
        except (OSError,subprocess.SubprocessError) as exc:
            def text(value):
                return value.decode(errors='replace') if isinstance(value,bytes) else value
            records.append({'command':args,'exit':None,'error':type(exc).__name__,
                            'message':str(exc),'stdout':text(getattr(exc,'stdout',None)),
                            'stderr':text(getattr(exc,'stderr',None))})
            raise
        records.append({'command':args,'exit':reply.returncode,'stdout':reply.stdout,'stderr':reply.stderr})
        if check:reply.check_returncode()
        return reply
    def ctl(*args,check=True):
        return run(['systemctl','--user',*args],check=check,capture_output=True,text=True,timeout=15)
    def diagnostics():
        # Query only this UUID's units, before removal/reload loses their state.
        first_record=len(records)
        commands=[
            ['systemctl','--user','show',tag+'.timer',
             '--property=Id,LoadState,ActiveState,SubState,UnitFileState,FragmentPath,'
             'TimersMonotonic,AccuracyUSec,RandomizedDelayUSec,LastTriggerUSec,'
             'LastTriggerUSecMonotonic,NextElapseUSecMonotonic,Triggers,Result'],
            ['systemctl','--user','show',tag+'.service',
             '--property=Id,LoadState,ActiveState,SubState,FragmentPath,Result,'
             'ExecMainCode,ExecMainStatus,ExecMainPID,ExecMainStartTimestamp,'
             'ExecMainExitTimestamp,InvocationID,TriggeredBy'],
            ['journalctl','--user','--unit='+tag+'.timer','--unit='+tag+'.service',
             '--no-pager','--all','--lines=100','--output=short-precise'],
        ]
        for command in commands:
            try:
                reply=run(command,check=False,capture_output=True,text=True,timeout=5)
                if reply.returncode:
                    print('Diagnostic command failed (recorded): '+str(command),file=sys.stderr)
            except (OSError,subprocess.SubprocessError) as exc:
                # Retain the original proof failure and still attempt the next
                # unique-unit diagnostic; the failed command is in records.
                print('Diagnostic command error (recorded): '+str(exc),file=sys.stderr)
        (root/'failure-diagnostics.json').write_text(json.dumps(records[first_record:],indent=2)+'\n')
    store=None
    try:
        command=[sys.executable,str(Path(__file__).with_name('capture_disposable_timer.py')),
                 str(root/'artifacts'),tag,sys.executable,'-c','print("isolated source native result")']
        # systemd command-line escaping: literal % and $, quoted args, no shell.
        start=' '.join(json.dumps(a.replace('%','%%').replace('$','$$')) for a in command)
        with service_file.open('x') as stream:
            created.append(service_file)
            stream.write('[Unit]\nDescription=UI26 unique disposable source\n[Service]\nType=oneshot\nExecStart='+start+'\n')
        with timer_file.open('x') as stream:
            created.append(timer_file)
            stream.write('[Unit]\nDescription=UI26 unique disposable timer\n[Timer]\nOnActiveSec=1s\nOnUnitActiveSec=1h\nAccuracySec=1ms\nRandomizedDelaySec=0\nUnit='+tag+'.service\n[Install]\nWantedBy=timers.target\n')
        (root/'unit-files.json').write_text(json.dumps({p.name:p.read_text() for p in created},indent=2)+'\n')
        ctl('daemon-reload')
        if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
            raise SystemExit('STOP_REQUESTED; disposable timer not enabled')
        ctl('enable','--now',tag+'.timer')
        timer=SystemdTimers({tag:tag+'.timer'},run=run,user=True)
        assert timer.read(tag)['enabled'] is True
        deadline=time.monotonic()+12
        while not list((root/'artifacts'/tag).glob('*.json')):
            if time.monotonic()>=deadline:raise TimeoutError('Disposable native terminal artifact absent')
            time.sleep(.1)
        if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
            raise SystemExit('STOP_REQUESTED; preserving native artifact')
        def open_core(migrate=False):
            nonlocal store
            store=Store(root/'core.db',root/'blobs')
            if migrate:store.conn.executescript((BACKEND/'core/assisthub_core/ui26_schema_routines_guard.sql').read_text())
            binding={'provider':'systemd','job_id':tag,'principals':['disposable-owner'],
                     'timezone':'UTC','history_complete':False}
            service=RoutineService(store,{'systemd':timer},[binding])
            identity={'authenticated':True,'principal':'disposable-owner'}
            hook=SourceTimerHook(RoutineConsumer(service,[identity]),root/'artifacts',[tag])
            timer.result_reader=hook.results
            hook.tick()
            return service,identity,hook
        service,identity,hook=open_core(True)
        value=service.call('get',{'provider':'systemd','job_id':tag},identity)
        assert value['observed_run_count']==1 and value['provider']=='systemd' and value['run_count'] is None
        run_id=value['runs'][0]['run_id']
        loaded=service.call('result',{'provider':'systemd','job_id':tag,'run_id':run_id},identity)
        assert 'isolated source native result' in loaded['result']['text']
        ctl('disable','--now',tag+'.timer')
        assert timer.read(tag)['enabled'] is False
        store.close();store=None
        service,identity,hook=open_core()
        hook.tick()
        assert service.call('get',{'provider':'systemd','job_id':tag},identity)['observed_run_count']==1
        if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
            raise SystemExit('STOP_REQUESTED; disposable timer not re-enabled')
        ctl('enable','--now',tag+'.timer')
        assert timer.read(tag)['enabled'] is True
        print(json.dumps({'status':'PASS','scope':'unique Linux user unit + native invocation/artifact + real temporary Core',
                          'root':str(root),'unit':tag,'run_id':run_id}))
    except BaseException as exc:
        diagnostics()
        (root/'failure.json').write_text(json.dumps({
            'unit':tag,'error':type(exc).__name__,'message':str(exc),
            'observed_at':datetime.now(timezone.utc).isoformat(),
            'diagnostics':'failure-diagnostics.json; persisted before cleanup'},indent=2)+'\n')
        raise
    finally:
        if store is not None:store.close()
        if created:
            ctl('disable','--now',tag+'.timer',check=False)
            ctl('stop',tag+'.service',check=False)
            for path in created:path.unlink(missing_ok=True)
            ctl('daemon-reload',check=False)
            ctl('reset-failed',tag+'.service',tag+'.timer',check=False)
        (root/'commands.json').write_text(json.dumps(records,indent=2)+'\n')
        print('Preserved evidence and data: '+str(root))


if __name__=='__main__':main()
