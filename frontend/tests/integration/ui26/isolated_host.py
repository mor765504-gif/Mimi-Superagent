"""Explicit external protocol fixtures around the actual unified application.

All app routes, Core services/migrations, auth, materials and P5 IPC are real.
Only native Hermes HTTP and provider account observations are synthetic here.
No outbox consumer, scheduler, real model, or LLM child process runs.
"""
from contextlib import ExitStack
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
import json
from pathlib import Path
import secrets
import threading
from urllib.parse import urlsplit

TEST_CONFIGURATION = True
SCOPE = ('integration-owner', 'integration-profile')
SELECTOR = 'isolated-owner-selector'
AUTH = dict(authenticated=True, principal=SCOPE[0], profile=SCOPE[1],
            allowed_sessions=['session-a','session-b'], allowed_seats=['mimi','c0'])
MEMORY_GRANT = dict(principal=SCOPE[0], profile=SCOPE[1], owner_ref='synthetic-owner',
    scope='shared:preferences', selector='integration-memory', read=True, write=True)
# Synthetic registry input only; RegistryReader supplies validation/projection.
SYNTHETIC_SEATS = [
    dict(id='mimi',name='秘秘',layer='middle',parent=None,status='active'),
    dict(id='c0',name='总控',layer='core',parent='mimi',status='active'),
    dict(id='law',name='法务',layer='support',parent='mimi',status='active'),
    dict(id='sec',name='安全',layer='support',parent='mimi',status='active'),
]
MARKUP = '```mimi-ui\n<Card title="Isolated protocol output"><Slider name="hours" min="1" max="8" value="2"/><Actions><Button turn="Use selected hours">Continue</Button></Actions></Card>\n```'


class NativeProtocol:
    """Hermes boundary fixture ONLY, never an application/business substitute."""
    def __init__(self, session_db=None):
        self.session_db = session_db
        self.messages = {sid: [] for sid in AUTH['allowed_sessions']}
        self.calls = []
        self.job = dict(id='morning', name='Isolated morning', enabled=True,
            schedule='0 8 * * *', prompt='synthetic job')
        native = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def reply(self, value, status=200):
                raw=json.dumps(value).encode();self.send_response(status)
                self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)))
                self.end_headers();self.wfile.write(raw)
            def do_GET(self):
                path=urlsplit(self.path).path
                native.calls.append(dict(method='GET',path=path))
                if path=='/api/sessions':
                    return self.reply(dict(data=[dict(id=s,title=s) for s in native.messages]))
                if path.startswith('/api/sessions/') and path.endswith('/messages'):
                    sid=path.split('/')[3]
                    return self.reply(dict(session_id=sid,data=native.messages.get(sid,[])))
                if path.startswith('/api/sessions/'):
                    sid=path.split('/')[3]
                    if sid not in native.messages:return self.reply(dict(error=dict(code='NOT_FOUND')),404)
                    return self.reply(dict(session=dict(id=sid,title=sid)))
                if path=='/api/jobs':return self.reply(dict(jobs=[native.job]))
                if path=='/api/jobs/morning':return self.reply(dict(job=native.job))
                if path.startswith('/v1/runs/'):
                    return self.reply(dict(run_id=path.split('/')[-1],status='completed',session_id='session-a',output=MARKUP))
                return self.reply(dict(error=dict(code='FIXTURE_PATH_NOT_IMPLEMENTED')),404)
            def do_POST(self):
                path=urlsplit(self.path).path
                body=json.loads(self.rfile.read(int(self.headers.get('Content-Length','0'))) or b'{}')
                native.calls.append(dict(method='POST',path=path,body=body))
                if path=='/api/sessions':
                    sid=body.get('id') or 'session-'+secrets.token_hex(8)
                    native.messages[sid]=[]
                    if native.session_db is not None:
                        native.session_db.create_session(sid,source='api_server',profile_name=SCOPE[1])
                    return self.reply(dict(session=dict(id=sid,title=body.get('title',sid))),201)
                if path in ('/api/jobs/morning/pause','/api/jobs/morning/resume'):
                    native.job['enabled']=path.endswith('/resume');return self.reply(dict(job=native.job))
                if path.startswith('/api/sessions/') and path.endswith(('/chat','/chat/stream')):
                    sid=path.split('/')[3];rows=native.messages.setdefault(sid,[]);rid='run-'+secrets.token_hex(4)
                    user=dict(id='user-'+rid,session_id=sid,role='user',content=body['message'])
                    assistant=dict(id='assistant-'+rid,session_id=sid,role='assistant',content=MARKUP)
                    link=dict(origin_session_id=sid,session_id=sid,run_id=rid,stream_message_id=assistant['id'],message_id=assistant['id'],role='assistant',native_identity='verified',run_status='completed')
                    user_link={**link,'role':'user','stream_message_id':user['id'],'message_id':user['id']}
                    user['native_message_identity']=user_link
                    assistant['native_message_identity']=link
                    rows.extend([user,assistant])
                    if path.endswith('/stream'):
                        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
                        for seq,(name,payload) in enumerate([
                            ('run.started',dict(user_message=user,native_user_message_identity=user_link)),
                            ('message.started',dict(message_id=assistant['id'])),
                            ('assistant.completed',dict(message_id=assistant['id'],content=MARKUP,native_message_identity=link)),
                            ('run.completed',dict(message_id=assistant['id'],native_message_identity=link))]):
                            payload.update(session_id=sid,run_id=rid,seq=seq)
                            self.wfile.write(('event: '+name+'\ndata: '+json.dumps(payload)+'\n\n').encode());self.wfile.flush()
                        return
                    return self.reply(dict(object='hermes.session.chat.completion',session_id=sid,message=assistant,run_id=rid,native_message_identity=link))
                return self.reply(dict(error=dict(code='FIXTURE_PATH_NOT_IMPLEMENTED')),404)
            def do_DELETE(self):
                sid=urlsplit(self.path).path.split('/')[-1]
                native.messages.pop(sid,None)
                self.reply(dict(id=sid,deleted=True))
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url='http://127.0.0.1:'+str(self.server.server_port)

    def close(self):
        self.server.shutdown();self.server.server_close();self.thread.join(timeout=5)


def build(core_host, root, state_root, *, host_ports=None, workshop_prepare=False):
    from assisthub_core.memory_service import bind_host_memory, MemoryService
    from adapters.ui26_connections import Source
    from adapters.ai_daily.ui26_feed import AiDailyProvider
    from adapters.ai_daily import ui26_feed
    from server.features.target_role.hermes import HermesClient
    from server.shared.ui26_host import create_application
    from deploy.mimi_cli.ui26_host import NativeTransport
    from deploy.hermes.ui26_routines import HermesJobs
    from adapters.multimodal.ui26_materials import HermesMessageReader
    from assisthub_core.tools.authority import CAPABILITIES, HostAuthority, HostIdentity
    from assisthub_core.tools.registry import IMPLEMENTED_TOOLS
    state=Path(state_root).resolve()
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    stage=state/'staging';stage.mkdir(mode=0o700,exist_ok=True)
    core_host.material_staging_dir=str(stage)
    # Provision is permitted only for this newly empty synthetic memory authority.
    from assisthub_core.memory_service import host_memory_paths
    authority_path,control_path=host_memory_paths(core_host.store.db_path)
    guard=core_host.memory.recovery_guard or bind_host_memory(core_host.store,provision=not authority_path.exists() and not control_path.exists())
    core_host.memory=MemoryService(core_host.store,{
        MEMORY_GRANT['selector']:{k:MEMORY_GRANT[k] for k in ('owner_ref','scope','read','write')}},
        lambda:datetime.now(timezone.utc),recovery_guard=guard)
    session_db=(host_ports or {}).get('native_session_stores',{}).get(SCOPE)
    native = workshop = None
    tool_authority = tool_reference = None
    def cleanup():
        with ExitStack() as resources:
            resources.callback(guard.retire)
            if native: resources.callback(native.close)
            if workshop: resources.callback(workshop.close)
            if tool_reference: resources.callback(tool_authority.revoke, tool_reference)
    try:
        native=NativeProtocol(session_db);client=HermesClient(native.url)
        identities={SELECTOR:dict(AUTH)}
        def resolve(selector):
            return identities.get(selector)
        # TEST_CONFIGURATION only: this isolated fixture explicitly grants the
        # finite implemented inventory, never arbitrary names or browser claims.
        # Reuse the owning CoreServer authority when exposed by the host; the
        # standalone launcher supplies only a CoreServiceHost around one Store.
        tool_authority = getattr(core_host, 'tool_authority', None)
        if tool_authority is None:
            tool_authority = HostAuthority()
        tool_identity = HostIdentity(SCOPE[0], SCOPE[1],
            'isolated-synthetic-fixture-account', 'shared', 1)
        allowed_tools = frozenset(IMPLEMENTED_TOOLS)
        allowed_capabilities = frozenset(CAPABILITIES[name] for name in allowed_tools)
        def current_tool_identity():
            facts = resolve(SELECTOR)
            if (facts and facts.get('authenticated') is True and
                    (facts.get('principal'), facts.get('profile')) == SCOPE):
                return tool_identity
            return None
        tool_reference = tool_authority.register(current=current_tool_identity,
            permits=lambda identity, domain, operation: (
                identity == tool_identity and operation in allowed_tools and
                (domain, operation) in allowed_capabilities),
            catalog=allowed_capabilities, ttl=3600)
        token=secrets.token_urlsafe(24)
        (state/'browser-session-token').write_text(token);(state/'browser-session-token').chmod(0o600)
        def verify(request):
            cookie=SimpleCookie();cookie.load(request.headers.get('Cookie',''))
            actual=cookie.get('ui26_test_session')
            return SELECTOR if actual and secrets.compare_digest(actual.value,token) else None
        class ProviderObservation(Source):
            # Synthetic external account observation, not copied ConnectionService.
            permissions=('read','receive','browse','collect','follow')
            def probe(self):
                return dict(configured=True,authorized=True,healthy=True,target='synthetic-account',consumer_ready=True)
        source_objects={SCOPE:{name:ProviderObservation() for name in ('wecom','bilibili','gmail','calendar','zotero')}}
        source_grants={SCOPE:{name:('read','receive','browse','collect','follow','connect','disconnect') for name in source_objects[SCOPE]}}
        registry=state/'seats.json'
        if not registry.exists():
            registry.write_text(json.dumps(dict(seats=SYNTHETIC_SEATS),ensure_ascii=False))
        observations=state/'observations.jsonl';observations.touch(exist_ok=True)
        from workshop_candidate import WorkshopCandidate
        workshop=WorkshopCandidate(state,principal=SCOPE[0],prepare=workshop_prepare)
        control_store,control_service,control_client=workshop.store,workshop.service,workshop.client
        control=workshop.control
        app=create_application(core_host,root=root,identity_for=resolve,verify_session=verify,**(host_ports or {}),
                native_for=lambda identity:client,selectors={SCOPE:SELECTOR},legacy_scopes=[SCOPE],
                tool_bindings={SCOPE:(tool_authority,tool_reference)},
                source_objects=source_objects,source_grants=source_grants,
                feed_providers={SCOPE:{'ai_daily':AiDailyProvider.from_file(
                    Path(ui26_feed.__file__).parent/'fixtures/feed_sample.xml')}},
                preference_profiles={SELECTOR:dict(principal=SCOPE[0],profile=dict(timezone='Asia/Shanghai'))},
                memory_grants=[MEMORY_GRANT],
                genui_capability_provider=lambda auth,sid:dict(channel='ui26',supports_ui=True,supports_app=True),
                target_role=dict(roles=lambda:[]),
                registry=dict(registry_path=registry,source_kind='registry',source_id='isolated-synthetic-registry',registry_readers=[SCOPE[0]]),
                observations=dict(path=observations,source_id='isolated-synthetic-observations',readers=[SCOPE[0]],writers=[SCOPE[0]]),
                routine_providers={'hermes':HermesJobs(lambda path,method='GET',body=None:client.open(method,path,body))},
                routine_bindings=[dict(provider='hermes',job_id='morning',principals=[SCOPE[0]],profile=SCOPE[1],timezone='Asia/Shanghai',session_id='session-a')],
                materials=dict(registry_root=state/'materials',allowed_mimes=['application/pdf','image/png','audio/wav','text/plain'],message_reader=HermesMessageReader(lambda method,path:client.open(method,path))),
                approval=dict(transport=NativeTransport(client),action_bindings={}),
                notification=dict(spool_dir=state/'outbox',hermes_get=lambda path:client.open('GET',path),channels={}),
                services=dict(workshop_control=control,workshop_redo_repo_id='isolated',workshop_accept_repo_id='isolated',
                    workshop_deliver_repo_id='isolated',workshop_flags_repo_id='isolated'))
        app.test_boundary=dict(native=native,identities=identities,token=token,control_store=control_store,control_client=control_client,workshop=workshop)
    except BaseException:
        cleanup()
        raise
    return app,cleanup
