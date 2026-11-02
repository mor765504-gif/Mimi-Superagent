"""C0 ONLY. Three synthetic captures through existing selected native host.

DO NOT run during I0 local acceptance. No provider/model override is accepted.
C0 supplies an installed trusted module:function context manager, called with
artifact_dir=Path. It yields the exact build_scoring_job host bindings plus
store (actual disposable current Core Store), preferences (its current client),
services (actual U07 connections), bind_fake_bili (installs the supplied fake
API on that disposable same-account service), identity_provider, api_host (existing selected
APIServerAdapter), session_id, gateway_session_key, configured_profile_home,
native_execution_scope and confirmed_runtime_lock. The native session owner is
synthetic and its allowed profile/session is already provisioned by that host.
The Core DB must be inside artifact_dir. No fake native host/scorer/parser.

Credentials are JSON {ENV_NAME:value} from --credential-fd or explicitly named
--credential-env variables only; never argv values or files. Native prepared
secret scope keeps this invocation from hydrating profile .env files. No key,
prompt, raw provider response or native receipt is printed/saved by this script.
C0 retains any native session DB privately. Total watchdog defaults to 120s
(maximum 180s); timeout leaves started/unknown state and never retries. A durable started marker refuses a
second process run after uncertainty; the first process checks cached replay.

C0 command (NOT EXECUTED by I0):
  <existing-native-python> tests/ui26/scoring_host/c0_probe.py \
    --backend-root <integrated-backend> --native-root <existing-native-source> \
    --private-source <existing-private-capture-reference> \
    --host-factory <existing-C0-bootstrap-module:function> \
    --artifact-dir <private-disposable-probe-root> --credential-fd <FD>
Only C0 may execute live, with a bounded transport deadline/budget. Real Bili
is always replaced by the existing protocol opener. Thresholds 7/7 and folder
99 are synthetic policy, never user configuration. Original 36+U26 unchanged.
"""
from __future__ import annotations
import argparse
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import importlib
import io
import json
import os
from pathlib import Path
import sys
import signal
from urllib.parse import parse_qs, urlsplit


class ProbeError(ValueError):
    pass


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for flag in ['backend-root','native-root','private-source','artifact-dir']:
        parser.add_argument('--'+flag,type=Path,required=True)
    parser.add_argument('--host-factory',required=True)
    parser.add_argument('--deadline-seconds',type=int,choices=range(30,181),default=120)
    creds=parser.add_mutually_exclusive_group(required=True)
    creds.add_argument('--credential-fd',type=int)
    creds.add_argument('--credential-env',action='append')
    args=parser.parse_args()
    if Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED').exists():return 75
    root=args.artifact_dir.resolve()
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    if root.stat().st_uid!=os.getuid() or root.stat().st_mode&0o077:raise ProbeError('private_probe_root_required')
    def deadline(*_):raise TimeoutError('bounded_probe_deadline')
    signal.signal(signal.SIGALRM,deadline);signal.alarm(args.deadline_seconds)
    marker=root/'started.json'
    # Reserve before loading host/provider state. Never auto-rekey or silently retry.
    with marker.open('x') as stream:json.dump({'state':'started','live_call_limit':3,'real_bili':False},stream)
    secrets={name:os.environ[name] for name in args.credential_env or []}
    if args.credential_fd is not None:
        with os.fdopen(os.dup(args.credential_fd),'rb') as stream:raw=stream.read(1024*1024+1)
        if len(raw)>1024*1024:raise ProbeError('credential_fd_oversize')
        secrets=json.loads(raw);del raw
    if not isinstance(secrets,dict) or not secrets or any(not isinstance(k,str) or not isinstance(v,str) or not v for k,v in secrets.items()):
        raise ProbeError('credential_mapping_required')
    backend=args.backend_root.resolve()
    sys.path[:0]=[str(backend),str(backend/'core'),str(backend/'deploy/hermes'),str(backend/'deploy/mimi-bili'),
                  str(args.native_root.resolve()),str(backend/'tests/ui26/scoring_host')]
    from gateway.platforms.api_server import APIServerAdapter
    from gateway.run import _profile_runtime_scope
    from hermes_cli.profiles import get_profile_dir
    from agent.title_generator import _auto_title_enabled,_model_title_upgrade_enabled
    from assisthub_core.store import Store
    from deploy.mimi_cli.ui26_host import bili_job_factory
    from bili_api import BiliAPI
    import check as capture
    capture.PRIVATE_SOURCE=args.private_source.resolve()
    module,symbol=args.host_factory.split(':',1)
    # Native output stays in memory; only the bounded sanitized summary escapes.
    with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()),getattr(importlib.import_module(module),symbol)(artifact_dir=root) as bindings:
        bindings=dict(bindings);store=bindings.pop('store')
        if not isinstance(store,Store) or not Path(store.db_path).resolve().is_relative_to(root):
            raise ProbeError('actual_disposable_core_required')
        if bindings['services']['connections'].store is not store:
            raise ProbeError('same_disposable_core_authority_required')
        actual=bindings['api_host'];identity=bindings['identity_provider']()
        if not isinstance(actual,APIServerAdapter) or not identity['principal'].startswith('synthetic-'):
            raise ProbeError('existing_native_host_synthetic_owner_required')
        home=Path(bindings['configured_profile_home']).resolve()
        if get_profile_dir(identity['profile_id']).resolve()!=home:raise ProbeError('selected_profile_home_mismatch')
        class CredentialScopeHost:
            def __getattr__(self,name):return getattr(actual,name)
            def _profile_scope(self,profile):
                if profile!=identity['profile_id']:raise PermissionError('probe_profile_changed')
                return _profile_runtime_scope(home,prepared_secret_scope=secrets)
        bindings['api_host']=CredentialScopeHost()
        with bindings['api_host']._profile_scope(identity['profile_id']):
            # A bounded score probe must not trigger an unrelated title provider.
            # Inspect only; never rewrite the selected real profile settings.
            if _auto_title_enabled() and _model_title_upgrade_enabled():
                raise ProbeError('C0_host_must_bound_auxiliary_title_calls')
        producer=root/'synthetic-capture';producer.mkdir(mode=0o700)
        h=capture.SourceHarness(producer);h.batch=True;h.identity=deepcopy(identity)
        capture.patch_stopped_copy(h.source)
        wire=[]
        def fake_bili(request,timeout):
            wire.append((request.method,urlsplit(request.full_url).path))
            if request.method=='GET':
                bvid=parse_qs(urlsplit(request.full_url).query)['bvid'][0];aid,mid=capture.BATCH_VIDEOS[bvid]
                data=dict(bvid=bvid,aid=aid,owner=dict(mid=mid))
            else:data=None
            return io.BytesIO(json.dumps(dict(code=0,data=data)).encode())
        api=BiliAPI(cookie='SYNTHETIC',csrf='SYNTHETIC',opener=fake_bili)
        services=bindings.pop('services');preferences=bindings.pop('preferences');provider=bindings.pop('identity_provider')
        # C0's declared connection source has to bind these exact fake API methods;
        # do not replace an existing production source/grant in this script.
        install=bindings.pop('bind_fake_bili')
        install(api)  # C0 disposable service only, same U07 account authority.
        kwargs=bili_job_factory(services,preferences=preferences,identity_provider=provider,
            account_mid=17,round_path=h.source/'bili_round.py',scoring_setup=dict(**bindings,
                api=api,interests_provider=lambda _:['Synthetic captured learning evidence'],
                artifact_dir=h.artifacts,job_id='synthetic-c0-job',capture_id='synthetic-c0-attempt',
                threshold=7,author_threshold=7,folder_id=99,round_runner=h.run_process))
        _,digest,_=h.run(kwargs['runner'].__self__)
        sources=list(kwargs['captured_sources'](digest));assert len(sources)==3
        summaries=[]
        for source in sources:
            first=kwargs['scoring'].consume(source,expected_identity=identity)
            before=len(wire);again=kwargs['scoring'].consume(source,expected_identity=identity)
            assert first['analysis_status']=='succeeded' and again['reason']=='cached'
            assert again['native']==first['native'] and len(wire)==before
            assert type(first['native'].get('api_calls')) is int and first['native']['api_calls']<=1
            if not source['author_evidence']:assert first['rating']['author']['score'] is None
            summaries.append(dict(session_id=first['native']['session_id'],model=first['native']['model'],
                api_calls=first['native'].get('api_calls'),author_has_evidence=bool(source['author_evidence']),cached_replay=True))
        report=dict(status='PASS',calls=summaries,real_bili_actions=0,
            boundary='Actual selected native provider with synthetic content and fake Bili; only C0 execution establishes this evidence')
        marker.write_text(json.dumps({'state':'completed','real_bili':False})+'\n')
        (root/'sanitized-summary.json').write_text(json.dumps(report,indent=2)+'\n')
    signal.alarm(0)
    print(json.dumps({'status':'PASS','evidence':'sanitized-summary.json','real_bili_actions':0}));return 0

if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        # Do not emit exception text/tracebacks: providers may include credentials.
        result={'status':'FAIL','error_type':type(error).__name__,'automatic_retry':False}
        if isinstance(error,ProbeError):result['code']=str(error)
        print(json.dumps(result));raise SystemExit(1)
