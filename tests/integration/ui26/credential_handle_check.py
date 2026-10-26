"""Exercise the trusted inherited-FD launcher branch against a LOCAL model leaf."""
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import select
import shutil
from model_leaf import ModelLeaf


def main():
    root=Path(__file__).resolve().parents[3]
    native=Path(os.environ['UI26_NATIVE_ROOT']).resolve()
    state=Path(tempfile.mkdtemp(prefix='u26-model-fd-',dir='/tmp')).resolve()
    leaf=ModelLeaf();read_fd,write_fd=os.pipe();credential=secrets.token_urlsafe(32)
    try:
        os.write(write_fd,credential.encode());os.close(write_fd);write_fd=None
        command=[sys.executable,str(root/'tools/run-ui26-model.py'),'--python',sys.executable,
            '--backend',str(root/'.local/backend'),'--native',str(native),'--state-root',str(state),
            '--model','gpt-4o-mini','--provider','custom','--base-url',leaf.url,
            '--context-length','128000','--credential-fd',str(read_fd),'--fake-asr','--self-check']
        result=subprocess.run(command,pass_fds=(read_fd,),capture_output=True,text=True,timeout=120,cwd=root)
        assert credential not in result.stdout+result.stderr,'credential logged'
        assert result.returncode==0,(result.returncode,result.stdout,result.stderr)
        assert len(leaf.calls)==3,len(leaf.calls)
        assert all(not call.get('tools') for call in leaf.calls)
        assert all(call.get('max_tokens',call.get('max_completion_tokens'))==4096 for call in leaf.calls), 'model output cap changed'
        assert all('Remember native memory continuity' in json.dumps(call['messages']) for call in leaf.calls)
        assert not any(credential.encode() in p.read_bytes() for p in state.rglob('*') if p.is_file()),'credential persisted'
        api_calls=len(leaf.calls)
        # A separate fresh staged server exercises the non-fake launcher branch
        # with an explicitly local HTTP leaf. The external driver must neither
        # start a backend/model nor discover native/runtime paths from its env.
        browser_state=Path(tempfile.mkdtemp(prefix='u26-external-fd-',dir='/tmp')).resolve()
        evidence=Path(os.environ.get('UI26_FD_EVIDENCE_DIR',str(browser_state/'browser'))).resolve()
        token_read,token_write=os.pipe();credential_read,credential_write=os.pipe()
        os.write(credential_write,credential.encode());os.close(credential_write)
        server=None;browser_input=None;browser_write=None;token=None
        try:
            host_command=[sys.executable,str(root/'tools/run-ui26-model.py'),'--python',sys.executable,
                '--backend',str(root/'.local/backend'),'--native',str(native),'--state-root',str(browser_state),
                '--model','gpt-4o-mini','--provider','custom','--base-url',leaf.url,'--context-length','128000',
                '--credential-fd',str(credential_read),'--session-token-output-fd',str(token_write)]
            server=subprocess.Popen(host_command,pass_fds=(credential_read,token_write),stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=root)
            os.close(credential_read);credential_read=None;os.close(token_write);token_write=None
            assert select.select([token_read],[],[],45)[0],'session token FD timeout'
            token=os.read(token_read,129).decode().strip()
            assert 24<=len(token)<=128 and token!=credential,'isolated token not independent'
            # Keep the writer open until the browser finishes, like a live SSH
            # stdout stream. The driver must consume one line without EOF.
            browser_input,browser_write=os.pipe();os.write(browser_write,(token+'\n').encode())
            browser_env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR','CHROME_BIN') if k in os.environ}
            browser_env['UI26_EVIDENCE_DIR']=str(evidence)
            browser_root=browser_state/'driver'
            for rel in ['tools/run-ui26-model.py','tests/integration/ui26/native-browser-check.mjs','tests/integration/ui26/credential_handle_check.py','tests/integration/ui26/model_journey.py']:
                destination=browser_root/rel;destination.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(root/rel,destination)
            # These are LOCAL adapter-test IDs, never remote VPS claims.
            head=lambda cwd:subprocess.check_output(['git','-C',str(cwd),'rev-parse','HEAD'],text=True).strip()
            browser_command=['node','tests/integration/ui26/native-browser-check.mjs','--external-base-url','http://127.0.0.1:18265',
                '--token-input-fd',str(browser_input),'--remote-ui-input','LOCAL_ADAPTER_TEST:'+head(root),
                '--remote-backend-input','LOCAL_ADAPTER_TEST:'+head(root/'.local/backend')]
            browser=subprocess.run(browser_command,pass_fds=(browser_input,),env=browser_env,capture_output=True,text=True,timeout=180,cwd=browser_root)
            assert credential not in browser.stdout+browser.stderr and token not in browser.stdout+browser.stderr,'secret logged by browser'
            assert browser.returncode==0,(browser.returncode,browser.stdout,browser.stderr)
            report=json.loads((evidence/'report.json').read_text())
            assert report['externalServer']['backendStarted'] is False and report['externalServer']['modelStarted'] is False
            assert report['sourceScope']=='LOCAL_HARNESS_ONLY_REMOTE_IDS_RECORDED_SEPARATELY'
            assert report['sourceBefore']['localHarness']['head'] is None
            assert not (browser_root/'.local/backend').exists() and not (browser_root/'.git').exists()
            assert len(leaf.calls)==api_calls+2,len(leaf.calls)
            assert all(not c.get('tools') and c.get('max_tokens',c.get('max_completion_tokens'))==4096 for c in leaf.calls)
            assert 'Slider named hours' in json.dumps(leaf.calls[api_calls]['messages'])
        finally:
            os.close(token_read)
            for fd in (token_write,credential_read,browser_input,browser_write):
                if fd is not None:os.close(fd)
            if server:
                if server.poll() is None:server.send_signal(signal.SIGINT)
                host_stdout,host_stderr=server.communicate(timeout=30)
                assert credential.encode() not in host_stdout+host_stderr and (token is None or token.encode() not in host_stdout+host_stderr),'secret logged by host'
                assert server.returncode==0,server.returncode
        assert not (browser_state/'browser-session-token').exists(),'token persisted by launcher'
        scanned=[state,browser_state,Path(report['profile']),evidence]
        for directory in scanned:
            for file in directory.rglob('*'):
                if file.is_file():
                    data=file.read_bytes()
                    assert credential.encode() not in data and token.encode() not in data,('secret persisted',str(file))
        print(json.dumps(dict(status='PASS',boundary='FULL_NATIVE_FD_BRANCH_LOCAL_FAKE_MODEL_HTTP_ONLY',model_calls=len(leaf.calls),api_journey_calls=api_calls,external_browser_calls=2,max_output_tokens=4096,max_iterations=4,asr='API journey uses same native candidate; fake provider',external_browser_report=str(evidence/'report.json'),credential_and_ui_token_separate=True,external_backend_started=False,external_model_started=False,secret_in_argv=False,secret_logged=False,secret_persisted=False)))
    finally:
        os.close(read_fd)
        if write_fd is not None:os.close(write_fd)
        leaf.close()


if __name__=='__main__':main()
