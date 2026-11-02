"""Audited default P34 factories. No import-time config/credential/network reads.

Factories use Core's service-key authenticated live identity and durable turns.
Missing identity/key/Core mapping always fails closed, including saved reads.
"""
import asyncio
import copy
import os
from pathlib import Path
from threading import Event
from assisthub_core.core_protocol import CoreClient
from adapters.resources.mcp_bootstrap import StdioBinding
from adapters.intelligence import ExecutionContext, UsageSink
from adapters.public_research.mcp_server import ResearchMCPServer
from adapters.public_research.core_port import CoreResearchPort
from adapters.public_research.service import PublicResearchService
from adapters.public_research.github import GitHubAdapter
from adapters.intelligence.ports import make_port
from .research import combined_tools, HostWeb
from adapters.public_research.web import WebAdapter
from adapters.ebook_acquire.mcp_server import EbookMCPServer
from adapters.ebook_acquire.core_port import CoreResourcePort
from adapters.ebook_acquire.service import EbookService
from .ingress import IngressBridge
from .private import directory, read_secure, load_json
from .http import PublicHTTP, PublicTextPort, GitHubHTTP, MetadataHTTP
from .sources import sources as legal_sources
from adapters.notify.factory import get_documents

CONFIG_PATH=Path('/etc/assisthub-mcp/p34-host.json')


def config():
    value=load_json(CONFIG_PATH)
    if set(value)-{'identity','key_file','state_dir','document_env','archive_allowlist','bindings','wecom_chat_id'}:raise ValueError('unknown_host_config')
    for key in ('key_file','state_dir','document_env'):
        if not isinstance(value.get(key),str) or not Path(value[key]).is_absolute():raise ValueError('absolute_host_path_required')
    return value


def configured_bridge(*,socket_path=None,scope_verifier=None,timeout=10.0):
    cfg=config()
    # Core socket is an installation path, not current-turn authority. The plugin
    # reads the same configured socket from its trusted host config/environment.
    if socket_path is None:
        socket_path=os.environ['ASSISTHUB_CORE_SOCKET']
    bindings=cfg.get('bindings')
    if bindings is None:
        identity=cfg['identity']
        bindings=[dict(platform=identity.get('platform','lark'),sender_id=identity['owner'],chat_id=identity['chat'])]
    else:
        if not isinstance(bindings,list) or any(not isinstance(b,dict) for b in bindings):raise ValueError('host_bindings_required')
        bindings=copy.deepcopy(bindings)
    owner=os.environ.get('ASSISTHUB_WECOM_OWNER_USERID','').strip()
    if owner and not any(b.get('platform')=='wecom' for b in bindings):
        chat=cfg.get('wecom_chat_id') or os.environ.get('ASSISTHUB_WECOM_CHAT_ID')
        # WeComAdapter._on_message uses the sender as chat_id for owner DMs
        # without chatid. The gateway hook builds this bridge too; the MCP
        # launcher's chat env is not present in the gateway process. Derive only
        # the same owner DM binding from operator config, never from message text.
        if chat is None:chat=owner
        if not isinstance(chat,str) or not chat.strip():raise ValueError('wecom_chat_id_required')
        binding=dict(platform='wecom',sender_id=owner,chat_id=chat)
        if binding not in bindings:bindings.append(binding)
    return IngressBridge(CoreClient(socket_path,timeout=timeout),identity=cfg['identity'],key=read_secure(cfg['key_file']),
                         state_dir=Path(cfg['state_dir'])/'ingress',scope_verifier=scope_verifier,bindings=bindings)


class SearchEvidenceUnavailable(RuntimeError):
    pass


def native_search_port():
    try:
        from adapters.search_evidence.host_web import NativeSearchPublicPort
        return NativeSearchPublicPort
    except ModuleNotFoundError as e:
        if e.name in ('adapters','adapters.search_evidence','adapters.search_evidence.host_web'):
            raise SearchEvidenceUnavailable('search_evidence_unavailable') from None
        raise


def turn_documents(turn, *, state_dir, credential_file=None, transport=None, cancelled=lambda:False, environ=None):
    # Routing authority is the verified capsule, never the process backend.
    env=dict(os.environ if environ is None else environ)
    env['ASSISTHUB_NOTIFY_BACKEND']=turn.platform
    if turn.platform=='wecom':
        from adapters.notify.factory import get_notifier
        from .documents import OutboxDocuments
        return OutboxDocuments(chat=turn.chat,state_dir=state_dir,
            notifier=get_notifier(source='p34_host',environ=env),cancelled=cancelled,
            # consumer.py:407-408 resolves to=owner to its environment userid;
            # :140-146 / :432 persist that userid as chat_id, not source_chat.
            recipient='owner',receipt_chat=turn.source_sender)
    return get_documents(chat=turn.chat,state_dir=state_dir,environ=env,
        credential_file=credential_file,transport=transport,cancelled=cancelled)


class DurableCancel(Event):
    def __init__(self,bridge,turn,core=None,execution_id=None):
        super().__init__(); self.bridge,self.turn,self.core,self.execution_id=bridge,turn,core,execution_id
    def is_set(self):
        if super().is_set():return True
        try:
            self.bridge.verify_mapping()
            if self.bridge.cancelled(self.turn.event_key):self.set()
            if self.core is not None and self.execution_id is not None:
                result=self.core.read_research_result(self.execution_id)
                if 'cancelled' in result.get('coverage',{}).get('gaps',[]):self.set()
        except Exception:self.set()
        return super().is_set()


class BoundClient:
    """No generic default-scope worker calls: every payload is service-key signed."""
    def __init__(self,bridge,turn):self.bridge,self.turn=bridge,turn
    def research(self,operation,args,*,scope):
        if scope!=self.turn.scope:raise ValueError('host_scope_mismatch')
        return self.bridge.turn_port.business('research',operation,args,self.turn.request_key)
    def resources(self,operation,args,*,scope):
        if scope!=self.turn.scope:raise ValueError('host_scope_mismatch')
        return self.bridge.turn_port.business('resources',operation,args,self.turn.request_key)


class BoundResearchPort(CoreResearchPort):
    def __init__(self,socket_path,bridge,turn):
        super().__init__(socket_path,scope=turn.scope); self.bridge,self.turn=bridge,turn
        self.client=BoundClient(bridge,turn)
    def attempt_active(self,execution_id,attempt_id,generation):
        if self.bridge.cancelled(self.turn.event_key):
            self.cancel_research_request(execution_id)
        return super().attempt_active(execution_id,attempt_id,generation)


class EventExecution:
    def __init__(self,*,bridge,turn,persistence,env,usage_sink,github,public_text,model_transport,web_search=None,
                 native_mode='lookup',native_host_cap=None,native_domains=()):
        self.bridge,self.turn,self.persistence=bridge,turn,persistence
        self.options=dict(env=env,usage_sink=usage_sink,transport=model_transport)
        self.github,self.public_text=github,public_text
        self.web_search=web_search
        self.native_mode,self.native_host_cap,self.native_domains=native_mode,native_host_cap,tuple(native_domains)
        self._execution_id,self._native_search=None,None
    async def execute(self,request):
        if self._execution_id is not None and request.execution_id!=self._execution_id:
            raise ValueError('discovery_execution_mismatch')
        self._execution_id=request.execution_id
        cancel=DurableCancel(self.bridge,self.turn,self.persistence,request.execution_id)
        def current_authority():
            self.bridge.verify_mapping()
            return all(getattr(self.turn,key)==self.bridge.identity[key] for key in ('owner','chat','profile','scope'))
        search=self.web_search
        if search is None:
            if self._native_search is None:
                port=native_search_port()
                self._native_search=port(request,owner_ref=self.turn.owner,
                    task_ref='p34:'+self.turn.event_key,cancel=cancel,current_authority=current_authority,
                    allowed_domains=self.native_domains,mode=self.native_mode,host_cap=self.native_host_cap)
            search=self._native_search
        context=ExecutionContext(self.turn.owner,self.turn.profile,'p34:'+self.turn.event_key,
            {'search_repositories','fetch_public_text','search_web'},cancel)
        # Build a fresh port on *each* authenticated event/execution. No mutable
        # long-lived model context and no contextvar propagation to child stdio.
        tools=combined_tools(github=self.github,public_text=self.public_text,web_search=search)
        return await make_port('public_research',context=context,public_tools=tools,**self.options).execute(request)
    def discovery_exports(self,execution_id):
        if execution_id!=self._execution_id:raise ValueError('discovery_execution_mismatch')
        return self._native_search.discovery_exports(execution_id) if self._native_search is not None else []


class SignedResearch(ResearchMCPServer):
    def __init__(self,socket_path,bridge,*,env,state_dir,github_transport=None,model_transport=None,http=None,public_text=None,web_search=None):
        super().__init__(None)
        self.socket_path,self.bridge=socket_path,bridge
        self.env=copy.deepcopy(env); self.root=directory(state_dir)
        self.http=http or PublicHTTP(); self.public_text=public_text or PublicTextPort(self.http)
        self.github=GitHubAdapter(github_transport or GitHubHTTP(self.http),environ={})
        self.model_transport,self.web_search=model_transport,web_search
        self.usage_sink=UsageSink(CoreClient(socket_path).record_usage,self.root/'usage')
    async def handle(self,message,*,request_key=None):
        if 'id' not in message:return None
        if message.get('method')!='tools/call':return await super().handle(message,request_key=None)
        try:
            msg=copy.deepcopy(message); params=msg['params']; args=params.get('arguments',{})
            if not isinstance(args,dict):raise ValueError()
            capsule=args.pop('_host_ingress',None)
            turn=self.bridge.verify(capsule,params['name'],args)
            if params['name']=='research_public' and self.web_search is None:native_search_port()
            self.usage_sink.replay()
            persistence=BoundResearchPort(self.socket_path,self.bridge,turn)
            executor=EventExecution(bridge=self.bridge,turn=turn,persistence=persistence,env=self.env,
                usage_sink=self.usage_sink,github=self.github,public_text=self.public_text,
                model_transport=self.model_transport,web_search=self.web_search)
            handler=ResearchMCPServer(PublicResearchService(persistence,HostWeb(executor,self.public_text,
                search_available=self.web_search is not None,native_search_available=self.web_search is None),self.github))
            return await handler.handle(msg,request_key=turn.request_key)
        except SearchEvidenceUnavailable:
            return {'jsonrpc':'2.0','id':message.get('id'),'error':{'code':-32000,
                'message':'search_evidence_unavailable','data':{'code':'search_evidence_unavailable'}}}
        except Exception:
            return {'jsonrpc':'2.0','id':message.get('id'),'error':{'code':-32602,'message':'Trusted default ingress or Core mapping unavailable'}}


class BoundResourcePort(CoreResourcePort):
    def __init__(self,socket_path,bridge,turn):
        super().__init__(socket_path,scope=turn.scope); self.bridge,self.turn=bridge,turn
        self.client=BoundClient(bridge,turn)
    def call(self,operation,args):
        self.bridge.verify_mapping()
        if operation not in ('read_ebook_request','read_artifact','read_delivery','record_delivery','delivery_readback_target','cancel_request') and self.bridge.cancelled(self.turn.event_key):
            raise ValueError('turn_cancelled')
        return super().call(operation,args)


class SignedEbooks(EbookMCPServer):
    def __init__(self,socket_path,bridge,*,state_dir,document_env=None,document_transport=None,metadata_transport=None,http=None,archive_allowlist=(),download_transport=None,resolver=None,sources=None):
        super().__init__(None)
        self.socket_path,self.bridge=socket_path,bridge; self.root=directory(state_dir)
        self.document_env,self.document_transport=document_env,document_transport
        self.http=http or PublicHTTP()
        self.sources=sources if sources is not None else legal_sources(metadata_transport or MetadataHTTP(self.http),archive_allowlist=archive_allowlist)
        self.download_transport=download_transport or self.http.transport
        self.resolver=resolver or self.http.resolver
        self.temp_dir=directory(self.root/'downloads')
    async def handle(self,message,*,request_key=None):
        if 'id' not in message:return None
        if message.get('method')!='tools/call':return await super().handle(message,request_key=None)
        try:
            msg=copy.deepcopy(message); params=msg['params']; args=params.get('arguments',{})
            if not isinstance(args,dict):raise ValueError()
            turn=self.bridge.verify(args.pop('_host_ingress',None),params['name'],args)
            core=BoundResourcePort(self.socket_path,self.bridge,turn)
            documents=None
            if params['name']=='deliver_ebook':
                documents=turn_documents(turn,credential_file=self.document_env,state_dir=self.root/'deliveries',
                    transport=self.document_transport,cancelled=DurableCancel(self.bridge,turn).is_set)
            service=EbookService(core,self.sources,transport=self.download_transport,resolver=self.resolver,
                                 temp_dir=self.temp_dir,documents=documents,cancelled=DurableCancel(self.bridge,turn).is_set)
            # P4 is sync; keep the gateway/stdio event loop available during IO.
            return await asyncio.to_thread(lambda: asyncio.run(EbookMCPServer(service).handle(msg,request_key=turn.request_key)))
        except Exception:
            return {'jsonrpc':'2.0','id':message.get('id'),'error':{'code':-32602,'message':'Trusted default ingress or Core mapping unavailable'}}


def build_research(socket_path,bridge,**kwargs):
    return StdioBinding(SignedResearch(socket_path,bridge,**kwargs),lambda:None)


def build_ebooks(socket_path,bridge,**kwargs):
    return StdioBinding(SignedEbooks(socket_path,bridge,**kwargs),lambda:None)


def default_research(*,socket_path,scope,env):
    if scope!='default':raise ValueError('host_scope_mismatch')
    cfg=config(); bridge=configured_bridge(socket_path=socket_path)
    return build_research(socket_path,bridge,env=env,state_dir=cfg['state_dir'])


def default_ebooks(*,socket_path,scope,env):
    if scope!='default':raise ValueError('host_scope_mismatch')
    cfg=config(); bridge=configured_bridge(socket_path=socket_path)
    return build_ebooks(socket_path,bridge,state_dir=cfg['state_dir'],document_env=cfg['document_env'],archive_allowlist=cfg.get('archive_allowlist',()))
