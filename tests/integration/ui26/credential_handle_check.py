"""Exercise the trusted inherited-FD launcher branch against a LOCAL model leaf."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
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
        print(json.dumps(dict(status='PASS',boundary='FULL_NATIVE_FD_BRANCH_LOCAL_FAKE_MODEL_HTTP_ONLY',model_calls=len(leaf.calls),max_output_tokens=4096,max_iterations=4,asr='same native candidate; fake provider',secret_in_argv=False,secret_logged=False,secret_persisted=False)))
    finally:
        os.close(read_fd)
        if write_fd is not None:os.close(write_fd)
        leaf.close()


if __name__=='__main__':main()
