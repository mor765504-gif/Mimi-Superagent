#!/usr/bin/env python3
"""Value-free local RC control, scoped to the recorded process identity."""
import fcntl, json, os, pathlib, signal, subprocess, sys, time
mimi_rc_home = pathlib.Path('/Users/jeonchoi/Library/Application Support/Mimi RC')
source = pathlib.Path('/Users/jeonchoi/Documents/Codex/2026-11-05/mac-1-2-core-hermes-3/work/stage1-rc')
identity_file = mimi_rc_home / 'service-identity.json'
pid_file = mimi_rc_home / 'service.pid'

def process(pid):
    def ps(field):
        return subprocess.run(['/bin/ps', '-ww', '-p', str(pid), '-o', field+'='], capture_output=True, text=True).stdout.strip()
    start, command = ps('lstart'), ps('command')
    return {'pid':pid, 'start':start, 'command':command} if start and command else None

def listeners():
    result = subprocess.run(['/usr/sbin/lsof', '-nP', '-t', '-iTCP:18280', '-sTCP:LISTEN'], capture_output=True, text=True)
    if result.returncode not in (0,1): raise RuntimeError('listener inspection failed')
    return {int(p) for p in result.stdout.split()}

def read_identity():
    if not identity_file.exists(): return None
    obj=json.loads(identity_file.read_text())
    if set(obj)!={'pid','start','command'} or type(obj['pid']) is not int or obj['pid']<2 or not obj['start'] or not obj['command']: raise RuntimeError('invalid identity record')
    return obj

def owned(record):
    if not record or process(record['pid']) != record: return False
    cmd=record['command']
    return all(x in cmd for x in (str(mimi_rc_home/'runtime/bin/python'), '-m deploy.mimi_cli.mimi_harness start', str(mimi_rc_home/'state'), str(source/'frontend'), str(mimi_rc_home/'config.json'), '--port 18280'))

def save(record):
    for target, data in ((identity_file,json.dumps(record)+'\n'),(pid_file,str(record['pid'])+'\n')):
        tmp=target.with_name('.'+target.name+'.tmp')
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f: f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,target)

def main():
    action=sys.argv[1] if len(sys.argv)>1 else 'info'
    if action=='info':
        print('http://127.0.0.1:18280/login');print('Login code path: '+str(mimi_rc_home/'state/authority/local-password'));return
    if action=='--show-login-code':
        print((mimi_rc_home/'state/authority/local-password').read_text().strip());return
    if action not in ('start','stop'): raise RuntimeError('Usage: rc [start|stop|info|--show-login-code]')
    with open(mimi_rc_home/'service-control.lock','a') as lock:
        os.chmod(lock.name,0o600);fcntl.flock(lock,fcntl.LOCK_EX)
        record=read_identity(); ports=listeners()
        if action=='start':
            if record and owned(record):
                if ports=={record['pid']}: print('RC already running; recorded process and listener verified');return
                raise RuntimeError('recorded RC exists but listener identity does not match')
            if record and process(record['pid']): raise RuntimeError('recorded PID is reused or identity changed; no action taken')
            if ports: raise RuntimeError('port 18280 occupied by an unowned listener')
            if pid_file.exists() and not record:
                old=pid_file.read_text().strip()
                if not old.isdigit() or int(old)<2: raise RuntimeError('invalid legacy PID record')
                if process(int(old)): raise RuntimeError('legacy PID still exists; no ownership proof, no action taken')
            env=os.environ.copy();env['PYTHONDONTWRITEBYTECODE']='1';env['PYTHONPATH']=f'{source}/backend:{source}/backend/core:{source}/frontend'
            args=[str(mimi_rc_home/'runtime/bin/python'),'-m','deploy.mimi_cli.mimi_harness','start','--state-root',str(mimi_rc_home/'state'),'--frontend-root',str(source/'frontend'),'--config',str(mimi_rc_home/'config.json'),'--port','18280']
            with open(mimi_rc_home/'service.log','ab',buffering=0) as log:
                p=subprocess.Popen(args,cwd=source,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
            current=None
            for _ in range(300):
                current=process(p.pid)
                if current and all(x in current['command'] for x in ('deploy.mimi_cli.mimi_harness start','--port 18280')): break
                if p.poll() is not None: raise RuntimeError('RC exited during startup; inspect private service.log')
                time.sleep(.1)
            if not current: raise RuntimeError('could not record RC identity; inspect process before further action')
            save(current)
            for _ in range(600):
                if owned(current) and listeners()=={p.pid}:
                    print(f'RC running; verified PID {p.pid} and listener 18280');return
                if p.poll() is not None: raise RuntimeError('RC exited during startup; inspect private service.log')
                time.sleep(.1)
            raise RuntimeError('RC started but listener not verified; identity retained, inspect before action')
        if not record or not owned(record) or ports!={record['pid']}: raise RuntimeError('RC identity or listener mismatch; no signal sent')
        if process(record['pid'])!=record or listeners()!={record['pid']}: raise RuntimeError('RC identity changed; no signal sent')
        os.kill(record['pid'],signal.SIGTERM);print(f'Stop requested for verified RC PID {record["pid"]}')
        for _ in range(150):
            if process(record['pid'])!=record and not listeners(): print('RC exit and port release verified');return
            time.sleep(.1)
        raise RuntimeError('stop requested; exit and port release not both verified')

try: main()
except (OSError,ValueError,RuntimeError,json.JSONDecodeError) as exc:
    print(str(exc),file=sys.stderr);sys.exit(1)
