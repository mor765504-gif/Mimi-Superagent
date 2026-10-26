#!/usr/bin/env python3
"""Isolated full-native UI26 model-only launcher.

C0 supplies non-secret model/provider/base URL and a credential via an inherited
readable FD. The credential stays in process, outside files, argv and output.
--fake-model enables ONLY a loopback OpenAI-compatible HTTP leaf for worker tests.
No gateway runner, cron ticker, plugin tree or external channel is started.
"""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--backend',type=Path,required=True);p.add_argument('--native',type=Path,required=True)
    p.add_argument('--state-root',type=Path,required=True);p.add_argument('--python',required=True)
    p.add_argument('--context-length',type=int,help='Actual host/model context capacity, at least native 64000 minimum');p.add_argument('--model');p.add_argument('--provider');p.add_argument('--base-url');p.add_argument('--credential-fd',type=int)
    p.add_argument('--session-token-output-fd',type=int,help='Inherited writable FD for the fresh isolated UI token; distinct from credential input, never stdout')
    p.add_argument('--fake-model',action='store_true');p.add_argument('--self-check',action='store_true')
    p.add_argument('--isolated-test-roles',action='store_true',help='Trusted synthetic test registry + actual U01/P1 dispatcher; same selected model')
    p.add_argument('--role-group-check',action='store_true',help='Bounded native role/group API check instead of the existing model journey')
    p.add_argument('--fake-asr',action='store_true',help='Actual native ASR authority with synthetic audio/provider leaf; no external ASR')
    p.add_argument('--port',type=int,default=18265);p.add_argument('--_child',action='store_true',help=argparse.SUPPRESS)
    a=p.parse_args();state=a.state_root.resolve();native=a.native.resolve();backend=a.backend.resolve()
    if a.role_group_check and not (a.self_check and a.isolated_test_roles):p.error('role-group-check requires self-check and isolated-test-roles')
    if not state.is_relative_to(Path('/tmp').resolve()) or state==Path('/tmp').resolve():p.error('new /tmp state directory required')
    if not (native/'.ui26-isolated-native').is_file():p.error('marked isolated pinned native source copy required')
    if (native/'.ui26-isolated-native').read_text().strip()!='c07501ec411b5364e5b12b7258c25a6a4c758545':p.error('native pin mismatch')
    if not 18260<=a.port<=18269:p.error('I0 loopback port required')
    if not a.fake_model and (not all((a.model,a.provider,a.base_url)) or a.credential_fd is None):p.error('explicit trusted model/provider/base URL/credential FD required')
    if not a.fake_model and (a.context_length is None or a.context_length<64000):p.error('trusted actual --context-length >= 64000 required')
    if a.fake_model and any((a.model,a.provider,a.base_url,a.credential_fd is not None)):p.error('fake leaf has no external endpoint/credential override')
    if a.session_token_output_fd is not None:
        if a.session_token_output_fd<3 or a.session_token_output_fd==a.credential_fd:p.error('session token output needs a separate inherited FD >= 3')
        os.fstat(a.session_token_output_fd)
    if not a._child:
        if state.exists() and any(state.iterdir()):p.error('state must be new and empty')
        state.mkdir(parents=True,exist_ok=True,mode=0o700)
        for child in ('home','hermes'): (state/child).mkdir(mode=0o700)
        env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR') if k in os.environ}
        env.update(HOME=str(state/'home'),HERMES_HOME=str(state/'hermes'),PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',UI26_ISOLATED='1',HF_HUB_OFFLINE='1',LITELLM_LOCAL_MODEL_COST_MAP='true',HERMES_SAFE_MODE='1')
        if a.credential_fd is not None:os.set_inheritable(a.credential_fd,True)
        if a.session_token_output_fd is not None:os.set_inheritable(a.session_token_output_fd,True)
        os.execve(a.python,[a.python,'-s',str(Path(__file__).resolve()),*sys.argv[1:],'--_child'],env)
    # No configuration / credentials can be discovered from the invoking user.
    os.chdir(state)
    sys.path[:0]=[str(native),str(backend),str(backend/'core'),str(backend/'deploy/hermes'),str(ROOT),str(ROOT/'tests/integration/ui26')]
    from deploy.mimi_cli.ui26_host import prepare_native_sources
    prepare_native_sources(native)
    from assisthub_core.store import Store
    from assisthub_core.service_host import CoreServiceHost
    from server.app import create_server
    from model_host import build
    fake=None;credential=None;server=None;cleanup=None
    if a.fake_model:
        from model_leaf import ModelLeaf
        fake=ModelLeaf();model='gpt-4o-mini';provider='custom';base_url=fake.url;credential='isolated-model-leaf'
    else:
        model,provider,base_url=a.model,a.provider,a.base_url
        with os.fdopen(a.credential_fd,'r') as handle:credential=handle.read(16385).strip()
        if not credential or len(credential)>16384:raise ValueError('credential handle is empty or oversized')
    asr_candidate=None
    if a.fake_asr:
        from asr_candidate import ASRCandidate
        asr_candidate=ASRCandidate(state)
    store=Store(state/'core.db',state/'blobs');host=CoreServiceHost(store,scopes={},
        **(dict(material_turn_verifier=asr_candidate.verifier) if asr_candidate is not None else {}))
    try:
        app,cleanup=build(host,ROOT,state,model=model,provider=provider,base_url=base_url,credential=credential,context_length=128000 if a.fake_model else a.context_length,
            asr_candidate=asr_candidate,isolated_roles=a.isolated_test_roles)
        server=create_server(app,a.port)
        if a.session_token_output_fd is not None:
            with os.fdopen(a.session_token_output_fd,'w') as handle:handle.write(app.test_boundary['token']+'\n')
        elif a.fake_model:
            (state/'browser-session-token').write_text(app.test_boundary['token']);(state/'browser-session-token').chmod(0o600)
        if a.self_check:
            import threading
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            if a.role_group_check:
                from role_group_journey import check
            else:
                from model_journey import check
            report=check(app,server.server_port,fake)
            if any(credential.encode() in file.read_bytes() for file in state.rglob('*') if file.is_file()):
                raise AssertionError('model credential persisted in isolated state')
            report['model_credential_persisted']=False
            (state/'model-report.json').write_text(json.dumps(report,indent=2)+'\n')
            print(json.dumps(report));server.shutdown();thread.join(5)
            if report.get('status')!='PASS':raise SystemExit(1)
        else:
            print(json.dumps(dict(url='http://127.0.0.1:'+str(a.port),mode='FULL_NATIVE_WITH_LOCAL_MODEL_LEAF' if fake else 'FULL_NATIVE_HOST_MODEL_ONLY',effective_toolsets=[],provider=provider,model=model)),flush=True)
            server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        credential=None
        if server:server.server_close()
        if cleanup:cleanup()
        host.material_authority.close();store.close()
        if fake:fake.close()


if __name__=='__main__':main()
