"""mount-v1 thin chat/seat adapter; domain authority remains Hermes/P1/Core."""
import json
import re
import threading
from urllib.parse import quote, unquote
from .hermes import HermesClient
from server.app import Request, Response
from server.shared.transport import ApiError

BASE='/api/features/target_role'

def escaped(value):
    return quote(str(value),safe='')


class ChatService:
    def __init__(self, config, app=None):
        self.config=config
        self.app=app
        self.locks=set()
        self.guard=threading.RLock()

    def identity(self,request):
        auth=request.auth
        if not auth.get('authenticated') or not auth.get('principal') or not auth.get('profile'):
            raise ApiError(401,'AUTH_REQUIRED','Trusted host principal required')
        return auth

    def allowed(self,auth,sid):
        provider=self.config.get('authorize_session')
        return bool(provider(auth,sid) if provider else sid in (auth.get('allowed_sessions') or []))

    def session(self,request,sid):
        auth=self.identity(request)
        if not self.allowed(auth,sid):raise ApiError(403,'SESSION_FORBIDDEN','Host has not authorized this session')
        return auth

    def client(self,auth):
        factory=self.config.get('hermes_for')
        client=factory(auth) if factory else self.config.get('hermes')
        if not isinstance(client,HermesClient):raise ApiError(503,'HERMES_UNBOUND','Trusted native HermesClient is not configured')
        return client

    def registry(self):
        provider=self.config.get('registry')
        if not callable(provider):raise ApiError(503,'REGISTRY_UNBOUND','U15 registry reader is not configured')
        result=provider()
        if not isinstance(result,dict) or not isinstance(result.get('seats'),list) or not result.get('version'):
            raise ApiError(502,'REGISTRY_INVALID','Expected U15 seats.v1 projection')
        # U15 owns the schema; runtime role_id is supplied only by host binding.
        result={**result,'seats':[dict(row) for row in result['seats']]}
        for row in result['seats']:
            binding=self.config.get('seat_bindings',{}).get(row.get('seat_id',row.get('id')), {})
            if 'role_id' in binding:row['role_id']=binding['role_id']
        return result

    def roles(self):
        provider=self.config.get('roles')
        if not callable(provider):raise ApiError(503,'ROLES_UNBOUND','Verified EngineeringRole provider is not configured')
        return provider()

    def targets(self,request):
        from adapters.capability_contracts.ui26_dispatch import select_seat, DispatchRejected
        auth=self.identity(request);registry=self.registry();roles=self.roles();seats=[]
        for row in registry['seats']:
            sid=row.get('seat_id',row.get('id'))
            if sid not in (auth.get('allowed_seats') or []):continue
            entry={'seat_id':sid,'name':row['name'],'role_id':row.get('role_id'),'available':False}
            try:entry.update(select_seat(registry,sid,registry['version'],auth,roles));entry['available']=True
            except DispatchRejected as e:entry.update(reason=str(e),code=e.code)
            binding=self.config.get('seat_bindings',{}).get(sid,{})
            if binding.get('session_id') and self.allowed(auth,binding['session_id']):entry['session_id']=binding['session_id']
            seats.append(entry)
        return {'version':registry['version'],'seats':seats,'source':registry.get('source')}

    def history(self,request,sid):
        auth=self.session(request,sid)
        # Native messages return effective (possibly rotated) session identity.
        result=self.client(auth).open('GET','/api/sessions/'+escaped(sid)+'/messages')
        dispatcher=self.config.get('dispatcher')
        return dispatcher.project_history(auth,result) if dispatcher else result

    def run(self,request,sid,rid):
        auth=self.session(request,sid);client=self.client(auth)
        run=client.open('GET','/v1/runs/'+escaped(rid))
        effective=client.open('GET','/api/sessions/'+escaped(sid)+'/messages')['session_id']
        if run.get('session_id') not in (sid,effective):raise ApiError(403,'RUN_FORBIDDEN','Run does not belong to the authorized session lineage')
        dispatcher=self.config.get('dispatcher')
        if dispatcher and hasattr(dispatcher,'recover'):dispatcher.recover(auth,run)
        return run

    def group_chat(self,request,sid,body,auth,group_admission=None):
        config=self.app.services.get('groups') if self.app else None
        if not isinstance(config,dict) or not callable(getattr(config.get('core'),'call',None)):
            raise ApiError(503,'GROUPS_CORE_UNAVAILABLE','Host Core GroupsService is not bound')
        if group_admission is None:
            # Derive group scope from Core's trusted session mapping, not a
            # browser-supplied group_id which can be omitted or substituted.
            from server.features.groups.feature import dispatch_group, group_for_session
            group = group_for_session(self.app, auth, sid)
            if group is not None or body.get('group_id'):
                if group is None or body.get('group_id') != group['group_id']:
                    raise ApiError(403,'GROUP_BINDING_REQUIRED','Group session requires its current group binding')
                if group['state'] != 'active':
                    raise ApiError(410,'GROUP_UNAVAILABLE','Group is not active')
                return dispatch_group(self.app,{'group_id':group['group_id'],'session_id':sid,
                    'seat_id':body.get('seat_id'),'expected_version':body.get('group_expected_version')},auth,
                    lambda admitted:self.chat(request,sid,group_admission=admitted))

    def authenticated_request(self,method,path,body=None,*,identity):
        """Host-only U14 port; reuse the ordinary authorization/preparation path."""
        match=re.fullmatch(r'/api/sessions/([^/]+)/(messages|chat|chat/stream)',path)
        if not match or (method,match[2]) not in {('GET','messages'),('POST','chat'),('POST','chat/stream')}:
            raise ApiError(400,'INVALID_NATIVE_PATH','Only native session history and chat are supported')
        request=Request(method,path,{}, {},body,auth=identity)
        sid=unquote(match[1])
        if method=='GET':return self.history(request,sid)
        # U14 ordinary turns cannot introduce a new role/runtime selection.
        if not isinstance(body,dict) or set(body)!={'message'}:
            raise ApiError(400,'INVALID_CHAT','Trusted action sender accepts only ordinary message text')
        request.u01_stream=match[2]=='chat/stream'
        return self.chat(request,sid)

    def chat(self,request,sid,group_admission=None):
        from adapters.capability_contracts.ui26_dispatch import DispatchRejected
        auth=self.session(request,sid);client=self.client(auth)
        body=request.json
        if not isinstance(body,dict) or set(body)-{'message','seat_id','expected_version','attachments','quote','group_id','group_expected_version'}:
            raise ApiError(400,'INVALID_CHAT','Only native message, target, attachments and quote are accepted')
        # An absent group domain is a standalone normal-session host. Once the
        # host declares groups, a missing/broken Core must never become bypass.
        if group_admission is None and ((self.app and ('groups' in self.app.services or 'groups' in self.app.features)) or 'group_id' in body):
            try:
                response=self.group_chat(request,sid,body,auth)
            except ModuleNotFoundError as error:
                if error.name not in ('server.features.groups','server.features.groups.feature'):raise
                raise ApiError(503,'GROUPS_CORE_UNAVAILABLE','U02 group admission adapter is not installed') from error
            if response is not None:return response
        stream=getattr(request,'u01_stream',True)
        message=body.get('message')
        if not isinstance(message,str) or not message.strip():raise ApiError(400,'EMPTY_MESSAGE','Nonempty message required')
        attachments=body.get('attachments') or []
        # MaterialRef integration must be real; do not silently drop attachments.
        native={'message':message}
        if attachments:
            convert=self.config.get('material_message')
            if callable(convert):native['message']=convert(message,attachments,auth)
            else:
                material_host=self.app.services.get('attachments') if self.app else None
                if material_host is None:raise ApiError(503,'MATERIALS_UNBOUND','U09 material host required')
                refs=[]
                for attachment in attachments:
                    if not isinstance(attachment,dict) or not attachment.get('request_key'):
                        raise ApiError(400,'INVALID_MATERIAL','Registered request_key and MaterialRef required')
                    receipt=material_host.call('lookup',{'session_id':sid,'request_key':attachment['request_key']},auth)
                    if receipt.get('status')!='registered' or receipt.get('material_ref')!=attachment.get('material_ref'):
                        raise ApiError(409,'MATERIAL_CHANGED','Material receipt no longer matches the draft')
                    refs.append(receipt['material_ref'])
                native['message']=message+'\n\n```mimi-materials\n'+json.dumps(refs,ensure_ascii=False)+'\n```'
        if body.get('quote'):
            native['message']=str(body['quote'])+'\n\n'+native['message'] if isinstance(native['message'],str) else native['message']
        # U26 may append trusted ephemeral instructions; browser instructions are rejected.
        instructions=self.config.get('instructions')
        if callable(instructions):native['instructions']=instructions(auth,sid)
        injector=self.app.services.get('gu_injection') if self.app else None
        if injector is None and self.app and 'gu_injection' in self.app.features:
            raise ApiError(503,'GENUI_UNAVAILABLE','UI capability injection is not registered')
        if injector is not None:
            try:
                native=injector.prepare_session_chat(auth,sid,native,trusted_instructions=native.get('instructions'))
            except PermissionError as error:
                raise ApiError(403,'GENUI_SESSION_FORBIDDEN',str(error)) from error
            except ValueError as error:
                raise ApiError(503,'GENUI_CAPABILITY_INVALID',str(error)) from error
        before=client.open('GET','/api/sessions/'+escaped(sid)+'/messages')
        key=(client.base_url,str(auth.get('profile')),before['session_id'])
        with self.guard:
            if key in self.locks:raise ApiError(409,'SESSION_BUSY','Session stream is already active')
            self.locks.add(key)
        receipt=None;upstream=None
        dispatcher=self.config.get('dispatcher')
        try:
            if body.get('seat_id'):
                if dispatcher is None:raise ApiError(503,'DISPATCH_UNBOUND','Trusted ControlDispatch is not configured')
                registry=self.registry()
                receipt=dispatcher.admit(registry,self.roles(),auth,body['seat_id'],body.get('expected_version'),sid,native['message'])
                receipt['before_ids']={str(m['id']) for m in before.get('data',[]) if m.get('id') is not None}
                target=receipt['target'];native.update(model=target['model_id'],require_model_lock=True)
                # Native effort semantics remain Hermes-owned; host map binds its
                # supported model_options, never invent a request field.
                binding=self.config.get('seat_bindings',{}).get(body['seat_id'],{})
                native['model_options']={**binding.get('model_options',{}), **({'reasoning':{'enabled':True,'effort':target['effort']}} if target.get('effort') else {})}
                with dispatcher.adapter.authority._lock:
                    dispatcher.fence(receipt)
                    upstream=client.open('POST','/api/sessions/'+escaped(sid)+'/chat'+('/stream' if stream else ''),native,stream=stream)
            else:
                upstream=client.open('POST','/api/sessions/'+escaped(sid)+'/chat'+('/stream' if stream else ''),native,stream=stream)
        except DispatchRejected as error:
            with self.guard:self.locks.discard(key)
            raise ApiError(error.status,error.code,str(error)) from error
        except Exception:
            with self.guard:self.locks.discard(key)
            if receipt:dispatcher.unknown(receipt)
            raise
        def release():
            with self.guard:self.locks.discard(key)
        if not stream:
            release()
            return upstream
        return Response(SessionProxy(upstream,client,sid,receipt,dispatcher,release),'text/event-stream; charset=utf-8')


class SessionProxy:
    """Forward native bytes without buffering the run; cleanup also before iteration."""
    def __init__(self,upstream,client,sid,receipt,dispatcher,release):
        self.upstream,self.client,self.sid=upstream,client,sid
        self.receipt,self.dispatcher,self.release=receipt,dispatcher,release
        self.closed=False;self.run_id=None
    def __iter__(self):
        try:
            if self.receipt:
                yield ('event: dispatch.accepted\ndata: '+json.dumps({'session_id':self.sid,'op_id':self.receipt['op_id'],
                       'target':self.receipt['target'],'enforcement_mode':self.receipt['enforcement_mode']})+'\n\n').encode()
            name=None;data=[];size=0
            while True:
                line=self.upstream.readline(1024*1024+1)
                if not line:break
                size+=len(line)
                if len(line)>1024*1024 or size>8*1024*1024:raise ApiError(502,'HERMES_PROTOCOL','Session SSE frame exceeds limit')
                if line.startswith(b'event:'):name=line[6:].strip().decode()
                if line.startswith(b'data:'):data.append(line[5:].strip())
                if not line.strip():
                    if data:
                        p=json.loads(b'\n'.join(data))
                        if p.get('run_id'):
                            if self.run_id and p['run_id']!=self.run_id:raise ApiError(502,'HERMES_PROTOCOL','Run identity changed within a stream')
                            self.run_id=p['run_id']
                            if name=='run.started' and self.receipt:self.dispatcher.started(self.receipt,self.run_id)
                    name=None;data=[];size=0
                yield line
        finally:self.close()
    def close(self):
        if self.closed:return
        self.closed=True;self.upstream.close()
        try:
            if self.receipt:
                if self.run_id:
                    try:run=self.client.open('GET','/v1/runs/'+escaped(self.run_id))
                    except ApiError:run={}
                    if run.get('status') in ('completed','cancelled','failed'):
                        try:
                            history=self.client.open('GET','/api/sessions/'+escaped(self.sid)+'/messages')
                            self.receipt['message_refs']=tuple('ui26:message:'+json.dumps({'session_id':history['session_id'],
                                'message_id':m['id'],'target':self.receipt['target']},sort_keys=True) for m in history.get('data',[])
                                if m.get('role')=='assistant' and m.get('id') is not None and str(m['id']) not in self.receipt.get('before_ids',set()))
                        except ApiError:pass
                    self.dispatcher.complete(self.receipt,run)
                else:self.dispatcher.unknown(self.receipt)
        finally:self.release()


def register(app):
    service=ChatService(app.services.get('target_role',{}),app)
    # Expose only the same host adapter for U02/I0 composition, no new ledger.
    app.services['target_role_adapter']=service
    app.services['u01_authenticated_request']=service.authenticated_request
    @app.route('GET',BASE+'/targets')
    def targets(request):return service.targets(request)
    @app.route('GET',BASE+'/sessions')
    def sessions(request):
        auth=service.identity(request);result=service.client(auth).open('GET','/api/sessions')
        return {**result,'data':[row for row in result.get('data',[]) if service.allowed(auth,row['id'])]}
    @app.route('POST',BASE+'/sessions')
    def create(request):
        auth=service.identity(request);grant=service.config.get('grant_session')
        if not callable(grant):raise ApiError(503,'SESSION_CREATE_UNBOUND','Trusted session ownership binder required')
        body=request.json or {}
        if not isinstance(body,dict) or set(body)-{'title'}:raise ApiError(400,'INVALID_SESSION','Only title is browser supplied')
        result=service.client(auth).open('POST','/api/sessions',body)
        grant(auth,result['session']['id'])
        return 201,result
    @app.route('GET',BASE+'/sessions/<session_id>/messages')
    def history(request):return service.history(request,request.params['session_id'])
    @app.route('GET',BASE+'/sessions/<session_id>/runs/<run_id>')
    def run(request):return service.run(request,request.params['session_id'],request.params['run_id'])
    @app.route('POST',BASE+'/sessions/<session_id>/chat/stream')
    def chat(request):return service.chat(request,request.params['session_id'])
