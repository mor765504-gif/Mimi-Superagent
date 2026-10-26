"""C0 ONLY: actual isolated Linux --user unit transitions and Core readback.

Not executed by U22. Creates only UUID-named units, removes only those units,
preserves the temporary Core database/results/logs. No production units touched.
Requires an existing user systemd manager and this candidate's Python/Core deps.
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
        reply=subprocess.run(args,**kwargs)
        records.append({'command':args,'exit':reply.returncode,'stdout':reply.stdout,'stderr':reply.stderr})
        return reply
    def ctl(*args,check=True):
        return run(['systemctl','--user',*args],check=check,capture_output=True,text=True,timeout=15)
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
            stream.write('[Unit]\nDescription=UI26 unique disposable timer\n[Timer]\nOnActiveSec=1s\nOnUnitActiveSec=1h\nUnit='+tag+'.service\n[Install]\nWantedBy=timers.target\n')
        ctl('daemon-reload')
        ctl('enable','--now',tag+'.timer')
        timer=SystemdTimers({tag:tag+'.timer'},run=run,user=True)
        assert timer.read(tag)['enabled'] is True
        deadline=time.monotonic()+12
        while not list((root/'artifacts'/tag).glob('*.json')):
            if time.monotonic()>=deadline:raise TimeoutError('Disposable native terminal artifact absent')
            time.sleep(.1)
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
        ctl('enable','--now',tag+'.timer')
        assert timer.read(tag)['enabled'] is True
        print(json.dumps({'status':'PASS','scope':'unique Linux user unit + native invocation/artifact + real temporary Core',
                          'root':str(root),'unit':tag,'run_id':run_id}))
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
