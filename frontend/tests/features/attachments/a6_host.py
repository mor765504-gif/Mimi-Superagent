"""Small test-owned wiring of existing I0/native/material/link ports; no app copy."""
import argparse
from datetime import datetime, timezone
import hashlib
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import secrets
import sys
import threading


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--candidate', type=Path, required=True)
    p.add_argument('--backend', type=Path, required=True)
    p.add_argument('--native', type=Path, required=True)
    p.add_argument('--state-root', type=Path, required=True)
    p.add_argument('--token-output-fd', type=int, required=True)
    p.add_argument('--fake-model', action='store_true')
    p.add_argument('--model'); p.add_argument('--provider'); p.add_argument('--base-url')
    p.add_argument('--credential-fd', type=int); p.add_argument('--context-length', type=int)
    p.add_argument('--c0-real-source', action='store_true')
    p.add_argument('--source-url')
    p.add_argument('--local-links', action='store_true')
    p.add_argument('--dependency-root',type=Path,help='Explicit isolated installed dependencies, never project source')
    p.add_argument('--_child', action='store_true')
    a = p.parse_args()
    state, root, backend, native = (x.resolve() for x in (a.state_root, a.candidate, a.backend, a.native))
    stop = Path(os.environ.get('UI26_STOP_REQUEST_FILE', Path.home()/'.control-plane/failover/STOP_REQUESTED'))
    if stop.exists(): p.error('STOP_REQUESTED')
    if not state.is_relative_to(Path('/tmp').resolve()): p.error('isolated /tmp state required')
    if a.c0_real_source != bool(a.source_url): p.error('C0 real source requires explicit supported URL')
    if a.fake_model:
        if any((a.model,a.provider,a.base_url,a.credential_fd is not None)): p.error('fake model has no provider override')
    elif not all((a.model,a.provider,a.base_url,a.credential_fd is not None,a.context_length and a.context_length>=64000)):
        p.error('trusted model fields and separate credential FD required')
    if a.credential_fd == a.token_output_fd or a.token_output_fd < 3: p.error('separate inherited token FD required')
    if not a._child:
        if state.exists(): p.error('fresh state required')
        state.mkdir(mode=0o700)
        for child in ('home','hermes'): (state/child).mkdir(mode=0o700)
        env = {k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR') if k in os.environ}
        env.update(HOME=str(state/'home'),HERMES_HOME=str(state/'hermes'),PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1',
                   UI26_ISOLATED='1',HF_HUB_OFFLINE='1',LITELLM_LOCAL_MODEL_COST_MAP='true',HERMES_SAFE_MODE='1',UI26_STOP_REQUEST_FILE=str(stop))
        os.set_inheritable(a.token_output_fd, True)
        if a.credential_fd is not None: os.set_inheritable(a.credential_fd, True)
        os.execve(sys.executable,[sys.executable,'-s',str(Path(__file__).resolve()),*sys.argv[1:],'--_child'],env)
    os.chdir(state)
    sys.path[:0] = [str(native),str(backend),str(backend/'core'),str(backend/'deploy/hermes'),str(root),str(root/'tests/integration/ui26')]
    if a.dependency_root: sys.path.append(str(a.dependency_root.resolve()))
    from deploy.mimi_cli.ui26_host import prepare_native_sources
    assert (native/'.ui26-isolated-native').read_text().strip() == 'c07501ec411b5364e5b12b7258c25a6a4c758545'
    prepare_native_sources(native)  # identical I0 launcher preparation on isolated source
    from assisthub_core.store import Store
    from assisthub_core.service_host import CoreServiceHost
    from server.app import create_server
    from model_host import build, SCOPE
    from adapters.multimodal.ui26_materials import AttachmentMaterials, HermesMessageReader, ShareIntakeMaterials
    fake = None
    if a.fake_model:
        from model_leaf import ModelLeaf
        fake = ModelLeaf(); model,provider,base_url,credential = 'gpt-4o-mini','custom',fake.url,'isolated-model-leaf'
    else:
        model,provider,base_url = a.model,a.provider,a.base_url
        with os.fdopen(a.credential_fd) as fd: credential = fd.read(16385).strip()
        if not credential or len(credential)>16384: raise ValueError('invalid credential FD')
    stage=state/'staging'; stage.mkdir(mode=0o700)
    store=Store(state/'core.db',state/'blobs')
    core=CoreServiceHost(store,scopes={})
    core.material_staging_dir=str(stage)
    if a.local_links:
        # The older engineering host requests a retired unbound legacy tool scope.
        # This browser journey needs no legacy tool access.
        import deploy.mimi_cli.ui26_host as host_module
        compose = host_module.compose
        def no_legacy_scope(*args, **kwargs):
            kwargs['legacy_scopes'] = []
            return compose(*args, **kwargs)
        host_module.compose = no_legacy_scope
    try:
        app,close=build(core,root,state,model=model,provider=provider,base_url=base_url,credential=credential,
                       context_length=128000 if fake else a.context_length)
    finally:
        if a.local_links: host_module.compose = compose
    native_runtime=app.test_boundary['native']
    # Existing build() lacks a generic materials argument. This is solely test
    # host DI before HTTP startup; no route/native handler is replaced.
    app.services['attachments']=AttachmentMaterials(core,registry_root=state/'materials',
        allowed_mimes=['text/plain','image/png','text/html'],message_reader=HermesMessageReader(native_runtime.client.open))
    downloads = thread = None
    transport = None
    local_mount = None
    if a.local_links:
        from server.shared.profiles_host import ProfilesHost
        from assisthub_core.ui26_profiles import NativeReadback
        from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
        from deploy.mimi_cli.mimi_link_features import mount_local_links
        port = object()
        facts = app.test_boundary['identity']
        profiles = ProfilesHost(core, selectors={SCOPE:'browser'}, identity_for=lambda selector:facts if selector=='browser' else None,
            scopes={SCOPE:dict(bindings={'mimi':'default'},config_revision='a6',native_port=port,clients={'default':native_runtime.client})})
        service = profiles.services[SCOPE]
        sessions = []
        for index in (1, 2):
            reservation=service.reserve('mimi','a6-local-'+str(index))
            attempt=service.mark_native_attempt(port,reservation['route_id'],reservation['revision'])
            route=service.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
            sid=route['native_sid']; native_runtime.db.create_session(sid,source='api_server',profile_name=SCOPE[1])
            sessions.append(sid)
        facts['allowed_sessions'] = list(dict.fromkeys([*facts['allowed_sessions'],*sessions]))
        ownership = C1NativeSessionOwnership(profiles,native_runtime.db,*SCOPE)
        fetch_stage=state/'local-fetch'; fetch_stage.mkdir(mode=0o700)
        local_mount=mount_local_links(app,ownership=ownership,materials=app.services['attachments'],
            stage_root=fetch_stage,retention_root=state/'local-retention',fake_ip_range='198.18.0.0/16')
        link_call = local_mount.service.call
        def observed_call(*args, **kwargs):
            try: return link_call(*args, **kwargs)
            except Exception as exc:
                import traceback
                frames = traceback.extract_tb(exc.__traceback__)
                logging.error('local link error type=%s code=%s frame=%s:%s', type(exc).__name__,
                    getattr(exc, 'code', ''), Path(frames[-1].filename).name, frames[-1].lineno)
                raise
        local_mount.service.call = observed_call
        @app.route('GET','/api/features/u09-a6/source')
        def source(request):
            if not request.auth.get('authenticated'): return 401,{}
            return dict(url='https://www.iana.org/domains/reserved', sessions=sessions, boundary='REAL_IANA_C1')
    else:
        from adapters.link_intake.fetch import SecureFetcher
        from adapters.share_intake.cache import SnapshotStore
        from adapters.share_intake.link_host import LinkHost, supported_url
        from adapters.share_intake.service import ShareIntake
        from adapters.share_intake.release_authority import ShareAuthorityState, ShareReleaseAuthority, ShareReceiptJournal, make_download_context
        from adapters.share_intake.download_server import make_http_handler
        cache=SnapshotStore(state/'link-cache')
        authority=ShareReleaseAuthority(ShareAuthorityState(state/'link-authority',principal=SCOPE[0]),store=cache,channels={})
        journal=ShareReceiptJournal(state/'link-receipts')
        guarded=make_download_context(cache,authority)
        def authenticated_context(handler):
            cookies=SimpleCookie(); cookies.load(handler.headers.get('Cookie',''))
            token=cookies.get('ui26_test_session')
            if not token or not secrets.compare_digest(token.value,app.test_boundary['token']): raise PermissionError('isolated_auth_required')
            return guarded(handler)
        downloads=ThreadingHTTPServer(('127.0.0.1',18266),make_http_handler(cache,b'a6-isolated-signing-secret-32bytes',download_context=authenticated_context))
        thread=threading.Thread(target=downloads.serve_forever,daemon=True); thread.start()
        class CorePort:
            def service(self,domain,operation,args):
                assert (domain,operation)==('materials','adopt_original')
                return core.call(domain,dict(operation=operation,args=args),privileged=True)
        class NoDelivery:
            def send_card(self,*args,**kwargs): raise AssertionError('unauthorized sender dispatch')
        transport=None
        if a.c0_real_source:
            from adapters.link_intake.providers.claude_artifact import _identity
            if not supported_url(a.source_url) or _identity(a.source_url) is None: raise ValueError('supported public Claude Artifact URL required')
            fetcher=SecureFetcher(stage)  # actual system resolver + pinned HTTP transport, no guard override
            source_url=a.source_url
        else:
            from adapters.link_intake.tests.test_provider_claude_artifact import page, URL
            from adapters.link_intake.tests.test_provider_chatgpt import Response, Transport
            transport=Transport(); transport.responses.extend([Response(page()),Response(page())])
            fetcher=SecureFetcher(stage,resolver=lambda *args:('93.184.216.34',),transport=transport)
            source_url=URL
        link_host=LinkHost(fetcher,CorePort(),store.blob_dir,state/'link-retained',release_authority=authority,receipt_journal=journal)
        share=ShareIntake(cache,b'a6-isolated-signing-secret-32bytes','http://127.0.0.1:18266',None,
            channels={'link':(NoDelivery(),'unauthorized-test-destination')},link_host=link_host,authority=authority)
        class ObservedLinks(ShareIntakeMaterials):
            def call(self,*args,**kwargs):
                try: return super().call(*args,**kwargs)
                except Exception:
                    import traceback
                    (state/'link-error.txt').write_text(traceback.format_exc())
                    logging.exception('U09 a6 isolated link host failure')
                    raise
        app.services['attachment_links']=ObservedLinks(share,bindings={(*SCOPE,'session-a'):'link'})
        @app.route('GET','/api/features/u09-a6/source')
        def source(request):
            if not request.auth.get('authenticated'): return 401,{}
            return dict(url=source_url,boundary='REAL_SECURE_FETCHER' if a.c0_real_source else 'CONTROLLED_PUBLIC_FETCH_TRANSPORT_FIXTURE')
    server=create_server(app,18265)
    with os.fdopen(a.token_output_fd,'w') as fd: fd.write(app.test_boundary['token']+'\n')
    try:
        print(json.dumps(dict(status='READY',app_port=18265,download_port=18266,normal_bootstrap=not app.fixture)),flush=True)
        server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        server.server_close()
        if local_mount:
            local_mount.close()
            assert 'attachment_links' not in app.services
            store.conn.execute('SELECT 1').fetchone()
            remaining = list(fetch_stage.iterdir())
            assert not remaining, 'local staged fetches remain'
            (state/'local-cleanup.json').write_text(json.dumps(dict(service_removed=True,caller_store_open=True,staging_empty=True)))
        if downloads:
            downloads.shutdown(); downloads.server_close(); thread.join(5)
        rows=native_runtime.client.open('GET','/api/sessions/session-a/messages?limit=500&order=oldest')
        (state/'native-observation.json').write_text(json.dumps(dict(history=rows,agents=native_runtime.agent_checks,
            all_message_rows=[dict(row) for row in native_runtime.db._read_all('SELECT id,session_id,role FROM messages')],
            model_calls=len(fake.calls) if fake else None,source_transport_calls=len(transport.calls) if transport else None,
            fixture_source=not a.c0_real_source,delivery='NOT_RUN/needs_authorization'),indent=2)+'\n')
        files={}
        for module in tuple(sys.modules.values()):
            file=getattr(module,'__file__',None)
            if not file: continue
            path=Path(file).resolve()
            for label,source_root in (('backend',backend),('native',native),('ui',root)):
                if path.is_relative_to(source_root) and path.is_file() and path.suffix=='.py':
                    files[label+'/'+str(path.relative_to(source_root))]=hashlib.sha256(path.read_bytes()).hexdigest(); break
        (state/'runtime-sources.json').write_text(json.dumps(files,indent=2)+'\n')
        close(); core.material_authority.close(); store.close()
        if fake: fake.close()


if __name__=='__main__': main()
