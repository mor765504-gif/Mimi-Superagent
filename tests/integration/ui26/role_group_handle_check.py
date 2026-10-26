"""FD-based API/browser entry verification; ONLY a loopback model HTTP leaf.

No external provider, SSH, production registry, account or real group touched.
"""
import json
import os
from pathlib import Path
import secrets
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from model_leaf import ModelLeaf


def main():
    root=Path(__file__).resolve().parents[3]
    native=Path(os.environ['UI26_NATIVE_ROOT']).resolve()
    idle_seconds=int(os.environ.get('UI26_ROLE_IDLE_SECONDS','0'))
    if idle_seconds not in (0,65):raise ValueError('local lease check supports only 0 or 65 real idle seconds')
    out=Path(os.environ.get('UI26_ROLE_EVIDENCE_DIR',root/'.local/i0-attempt11/fd-check')).resolve()
    out.mkdir(parents=True,exist_ok=False)
    state=Path(tempfile.mkdtemp(prefix='u26-role-fd-',dir='/tmp')).resolve()
    leaf=ModelLeaf();credential=secrets.token_urlsafe(32)
    command=[sys.executable,str(root/'tools/run-ui26-model.py'),'--python',sys.executable,
        '--backend',str(root/'.local/backend'),'--native',str(native),'--state-root',str(state),
        '--model','gpt-4o-mini','--provider','custom','--base-url',leaf.url,'--context-length','128000',
        '--isolated-test-roles']
    server=None;token=None;handles=[]
    try:
        api_state=Path(tempfile.mkdtemp(prefix='u26-role-api-fd-',dir='/tmp')).resolve()
        api_command=list(command)
        api_command[api_command.index('--state-root')+1]=str(api_state)
        ar,aw=os.pipe();handles.extend([ar,aw]);os.write(aw,credential.encode());os.close(aw);handles.remove(aw)
        api=subprocess.run(api_command+['--credential-fd',str(ar),'--self-check','--role-group-check'],
            pass_fds=(ar,),capture_output=True,text=True,cwd=root,timeout=120)
        os.close(ar);handles.remove(ar)
        assert credential not in api.stdout+api.stderr
        (out/'api.log').write_text(api.stdout+api.stderr)
        assert api.returncode==0,(api.returncode,api.stdout,api.stderr)
        api_report=json.loads((api_state/'model-report.json').read_text())
        assert api_report['status']=='PASS'
        api_calls=len(leaf.calls);assert api_calls==4,api_calls
        cr,cw=os.pipe();tr,tw=os.pipe();handles.extend([cr,cw,tr,tw])
        os.write(cw,credential.encode());os.close(cw);handles.remove(cw)
        server=subprocess.Popen(command+['--credential-fd',str(cr),'--session-token-output-fd',str(tw)],
            pass_fds=(cr,tw),stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=root)
        for fd in (cr,tw):os.close(fd);handles.remove(fd)
        assert select.select([tr],[],[],45)[0],'UI token FD timeout'
        token=os.read(tr,129).decode().strip();assert 24<=len(token)<=128 and token!=credential
        with sqlite3.connect(state/'p1/state.sqlite3') as db:
            initial_lease=json.loads(db.execute('SELECT body FROM controller_leases').fetchone()[0])
        idle_start=time.monotonic()
        if idle_seconds:time.sleep(idle_seconds)
        idle_elapsed=time.monotonic()-idle_start
        with sqlite3.connect(state/'p1/state.sqlite3') as db:
            maintained_lease=json.loads(db.execute('SELECT body FROM controller_leases').fetchone()[0])
        if idle_seconds:
            assert idle_elapsed>initial_lease['ttl_seconds']
            assert maintained_lease['issued_monotonic']>initial_lease['issued_monotonic']
            assert (maintained_lease['principal_ref'],maintained_lease['controller_epoch'])==(initial_lease['principal_ref'],initial_lease['controller_epoch'])
            assert maintained_lease['invalid_reason'] is None
        br,bw=os.pipe();handles.extend([br,bw]);os.write(bw,(token+'\n').encode())
        env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR','CHROME_BIN') if k in os.environ}
        env['UI26_EVIDENCE_DIR']=str(out/'browser')
        browser=subprocess.run(['node','tests/integration/ui26/role-group-browser.mjs',
            '--external-base-url','http://127.0.0.1:18265','--token-input-fd',str(br),
            '--remote-ui-input','LOCAL_ADAPTER_TEST:921ea7659805085c7392a4e95f52bec095c97bdb+working',
            '--remote-backend-input','LOCAL_ADAPTER_TEST:9f32cf9578b9d2d501ee7d8bf88d9ce21d5aa146'],
            pass_fds=(br,),env=env,capture_output=True,text=True,cwd=root,timeout=240)
        assert credential not in browser.stdout+browser.stderr and token not in browser.stdout+browser.stderr
        (out/'browser-command.json').write_text(json.dumps(dict(exit=browser.returncode,stdout=browser.stdout,stderr=browser.stderr),indent=2))
        assert browser.returncode==0,(browser.returncode,browser.stdout,browser.stderr)
        report=json.loads((out/'browser/report.json').read_text())
        assert report['backendStarted'] is False and report['modelStarted'] is False
        assert len(leaf.calls)==api_calls+2,len(leaf.calls)
        assert all(not call.get('tools') and call.get('max_tokens',call.get('max_completion_tokens'))==4096 for call in leaf.calls)
    finally:
        for fd in handles:os.close(fd)
        if server:
            if server.poll() is None:server.send_signal(signal.SIGINT)
            stdout,stderr=server.communicate(timeout=30)
            assert credential.encode() not in stdout+stderr and (token is None or token.encode() not in stdout+stderr)
            (out/'host.log').write_bytes(stdout+stderr)
        leaf.close()
    for directory in (state,api_state,out,Path(report['profile'])):
        for file in directory.rglob('*'):
            if file.is_file():
                raw=file.read_bytes()
                assert credential.encode() not in raw and token.encode() not in raw,('secret persisted',str(file))
    assert server.returncode==0,server.returncode
    summary=dict(status='PASS',boundary='FD_BRANCH_WITH_LOCAL_HTTP_MODEL_LEAF_ONLY',state=str(state),
        api_state=str(api_state),api_model_calls=api_calls,browser_model_calls=len(leaf.calls)-api_calls,
        model_calls=len(leaf.calls),tools=0,max_output_tokens=4096,max_iterations=4,
        credential_persisted=False,ui_token_persisted=False,token_pipe_kept_open=True,browser_checks=len(report['journey']['checks']),
        idle_seconds=idle_elapsed,initial_lease=initial_lease,maintained_lease=maintained_lease)
    (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary))


if __name__=='__main__':main()
