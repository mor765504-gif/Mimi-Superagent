"""Hermes authenticated event -> Core evidence -> signed per-call MCP capsule.

A capsule is a host capability, never an identity supplied by a model. Identity
comes only from gateway session APIs at issuance, checked against operator mapping.
Stable event/operation keys come from that authenticated event (not RPC ids/UUIDs).
Core authenticates the default service key and persists turn/operation bindings.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import time
from assisthub_core.contracts import make_envelope
from assisthub_core.p34 import operation_key
from .private import directory, locked, load_json, write_json

TOOLS=frozenset(('research_public','inspect_github','get_research_result','find_ebooks','get_ebook_request','acquire_ebook','deliver_ebook'))


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def encoded(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def operation_binding(event,tool,payload_hash,operations):
    operation=operation_key(event,tool,payload_hash)
    # Old inspect registrations retain their original grant and saved result.
    legacy=tool=='inspect_github' and tool in operations
    if legacy:operation=digest([event,tool])
    slot=operation if tool=='inspect_github' and not legacy else tool
    if slot in operations and operations[slot]!=payload_hash:raise ValueError('message_operation_payload_conflict')
    return operation,slot


@dataclass(frozen=True)
class TrustedTurn:
    owner: str
    chat: str
    profile: str
    scope: str
    event_key: str
    request_key: str
    tool: str = ""
    platform: str = "lark"


class IngressBridge:
    def __init__(self, core, *, identity, key, state_dir, ttl=300, clock=time.time, max_events=10000, scope_verifier=None):
        if set(identity)-{'owner','chat','profile','scope','platform'} or not {'owner','chat','profile','scope'} <= set(identity) or not all(isinstance(v,str) and v for v in identity.values()):
            raise ValueError('host_identity_required')
        if identity['profile']!='default' or identity['scope']!='default':raise ValueError('default_mapping_required')
        if not isinstance(key,bytes) or len(key)<32 or not 0<ttl<=900:raise ValueError('host_key_or_ttl_invalid')
        self.platform=identity.get('platform','lark')
        if self.platform not in ('lark','feishu','wecom'):raise ValueError('host_platform_required')
        self.core,self.identity,self.key=core,{k:identity[k] for k in ('owner','chat','profile','scope')},key
        from assisthub_core.p34 import SignedP34Client
        self.turn_port=SignedP34Client(core,key)
        self.scope_verifier=scope_verifier if scope_verifier is not None else self.turn_port.identity
        self.root=directory(state_dir); self.ttl,self.clock,self.max_events=ttl,clock,max_events

    def verify_mapping(self):
        if self.scope_verifier is None:raise ValueError("core_scope_mapping_unverifiable")
        actual=self.scope_verifier(self.identity["scope"])
        expected={k:self.identity[k] for k in ("owner","profile","chat")}
        if actual!=expected:raise ValueError("core_scope_mapping_mismatch")

    def event(self, who):
        if (not isinstance(who,dict) or who.get('platform') != self.platform or who.get('profile')!=self.identity['profile']
            or who.get('sender_id')!=self.identity['owner'] or who.get('chat_id')!=self.identity['chat']
            or not isinstance(who.get('message_id'),str) or not 0<len(who['message_id'])<=512):
            raise ValueError('trusted_gateway_identity_required')
        if self.platform=='lark' and who['message_id'].startswith('p34-platform:'):
            raise ValueError('trusted_gateway_identity_required')
        return digest([self.identity,self._message_id(who)])

    def _message_id(self,who):
        # Preserve legacy Lark keys and the existing Core identity protocol.
        if self.platform=='lark':return who['message_id']
        return 'p34-platform:'+self.platform+':'+digest(who['message_id'])

    def _receipt(self,envelope):
        r=self.core.ingest(envelope)
        if (r.get('status') not in ('accepted','duplicate') or not r.get('receipt_id')
            or r.get('content_hash')!=envelope['content_hash'] or r.get('idempotency_key')!=envelope['idempotency_key']):
            raise ValueError('core_turn_registration_rejected')
        return r['receipt_id']

    def register_turn(self,who,text):
        self.verify_mapping()
        event=self.event(who); path=self.root/(event+'.json')
        # Store only authenticated identity and input hash, not conversation bodies.
        payload=dict(self.identity,message_id=self._message_id(who),input_hash=digest(text if isinstance(text,str) else ''))
        registered=self.turn_port.call('register_turn',{'identity':self.identity,'message_id':self._message_id(who),'input_hash':payload['input_hash']})
        if registered.get('event_key')!=event:raise ValueError('core_turn_registration_rejected')
        with locked(self.root):
            if path.exists():
                old=load_json(path)
                if old['envelope']['payload']!=payload:raise ValueError('turn_payload_conflict')
                self._receipt(old['envelope']); return event
            if len(list(self.root.glob('*.json')))>=self.max_events:raise ValueError('ingress_capacity')
            envelope=make_envelope('hermes','p34:turn:'+event,'p34_authenticated_turn',payload,datetime.now(timezone.utc).isoformat())
            receipt=self._receipt(envelope)
            write_json(path,{'envelope':envelope,'receipt':receipt,'cancelled':False,'operations':{}})
        return event

    def issue(self,who,tool,args):
        self.verify_mapping()
        event=self.event(who)
        if tool not in TOOLS or not isinstance(args,dict) or '_host_ingress' in args or 'request_key' in args:raise ValueError('invalid_host_operation')
        with locked(self.root):
            path=self.root/(event+'.json')
            try:state=load_json(path)
            except OSError:raise ValueError('current_turn_unregistered') from None
            if state['cancelled']:raise ValueError('turn_cancelled')
            self._receipt(state['envelope'])
            payload_hash=digest(args)
            operation,slot=operation_binding(event,tool,payload_hash,state['operations'])
            authorized=self.turn_port.call('authorize',{'event_key':event,'tool':tool,'arguments_hash':payload_hash})
            if authorized.get('request_key')!=operation:raise ValueError('core_operation_registration_rejected')
            state['operations'][slot]=payload_hash; write_json(path,state)
            # Register exact operation evidence; Core ingest is not an authorization API.
            op_payload=dict(self.identity,event=event,tool=tool,arguments_hash=payload_hash)
            op_env=make_envelope('hermes','p34:ingress:'+operation,'p34_authenticated_ingress',op_payload,state['envelope']['observed_at'])
            self._receipt(op_env)
            claims=dict(self.identity,platform=self.platform,event=event,operation=operation,tool=tool,arguments_hash=payload_hash,
                        expires=self.clock()+self.ttl,envelope=state['envelope'],operation_envelope=op_env)
            return dict(claims,signature=hmac.new(self.key,encoded(claims),hashlib.sha256).hexdigest())

    def verify(self,capsule,tool,args):
        self.verify_mapping()
        try:
            if not isinstance(capsule,dict) or len(encoded(capsule))>32768:raise ValueError()
            claims=dict(capsule); signature=claims.pop('signature')
            if not isinstance(signature,str) or not hmac.compare_digest(signature,hmac.new(self.key,encoded(claims),hashlib.sha256).hexdigest()):raise ValueError()
            if any(claims[k]!=v for k,v in self.identity.items()) or claims.get('platform','lark')!=self.platform:raise ValueError()
            if (claims['tool']!=tool or tool not in TOOLS or claims['arguments_hash']!=digest(args)
                or not self.clock()<claims['expires']<=self.clock()+self.ttl+1):raise ValueError()
            event=claims['event']
            if event!=digest([self.identity,claims['envelope']['payload']['message_id']]):raise ValueError()
            with locked(self.root):
                state=load_json(self.root/(event+'.json'))
                operation,slot=operation_binding(event,tool,claims['arguments_hash'],state['operations'])
                if (claims['operation']!=operation or state['cancelled'] or state['envelope']!=claims['envelope']
                    or state['operations'].get(slot)!=claims['arguments_hash']):raise ValueError()
            authorized=self.turn_port.call('authorize',{'event_key':event,'tool':tool,'arguments_hash':claims['arguments_hash']})
            if authorized.get('request_key')!=claims['operation']:raise ValueError()
            self._receipt(claims['envelope']); self._receipt(claims['operation_envelope'])
            return TrustedTurn(**self.identity,platform=self.platform,event_key=event,request_key=claims['operation'],tool=tool)
        except Exception:
            raise ValueError('trusted_ingress_rejected') from None

    def cancelled(self,event):
        try:
            remote=self.turn_port.call('read_turn',{'event_key':event})
            return bool(remote['cancelled']) or bool(load_json(self.root/(event+'.json'))['cancelled'])
        except Exception:return True

    def cancel(self,who):
        self.verify_mapping()
        event=self.event(who)
        self.turn_port.call('cancel_turn',{'event_key':event})
        with locked(self.root):
            path=self.root/(event+'.json'); state=load_json(path); state['cancelled']=True; write_json(path,state)
