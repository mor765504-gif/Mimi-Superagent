"""Turn-local presentation and a small private, durable UI acceptance journal.

This owns UI choices/delivery uncertainty only. It never authorizes business work.
Canonical business data and approval handlers remain outside this module.
"""
from contextlib import contextmanager, asynccontextmanager, AsyncExitStack, nullcontext
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time
from contextvars import ContextVar
import re

NAMESPACE='assisthub.ui.v1'
CHOICE_WIRE_BYTES=64*1024


def _callback_diagnostic(stage, *, operator=None, same_loop=None, status=None, error=None):
    # Only fixed stage/status labels, presence booleans and exception class names.
    # Never pass payloads, identifiers, labels, exception messages or tracebacks.
    import logging
    fields={'stage':stage}
    if operator is not None:
        for name in ('open_id','user_id','union_id'):
            fields[name+'_present']=bool(getattr(operator,name,None))
    if same_loop is not None:fields['same_loop']=bool(same_loop)
    if status is not None:fields['status']=status
    if error is not None:fields['error_type']=type(error).__name__
    try:logging.getLogger('gateway.feishu_ui').info('callback %s',json.dumps(fields,sort_keys=True))
    except Exception:pass # Diagnostics must not change acceptance/response behavior.


@dataclass(frozen=True)
class TrustedTurn:
    app: str
    profile: str
    chat: str
    user: str
    session: str
    turn: str
    root_message_id: str

    def __post_init__(self):
        if any(not isinstance(v,str) or not v or len(v)>512 for v in asdict(self).values()):raise ValueError('trusted_turn_required')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def _write_json(path,value):
    # Same fsync/temp/replace discipline as upstream atomic_json_write; independent
    # narrow journal avoids the adapter's message_ids writer overwriting UI keys.
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.'+path.name+'.')
    try:
        with os.fdopen(fd,'w') as stream:
            json.dump(value,stream,ensure_ascii=False,sort_keys=True,allow_nan=False)
            stream.flush();os.fsync(stream.fileno())
        os.replace(tmp,path)
        fd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


class UiStore:
    def __init__(self,path,*,clock=time.time,writer=_write_json):
        self.path=Path(path);self.clock=clock;self.writer=writer

    @contextmanager
    def transaction(self):
        for path in (self.path,*self.path.parents):
            if path.is_symlink():raise ValueError('unsafe_ui_path')
        self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with os.fdopen(os.open(str(self.path)+'.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),'a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            try:
                if self.path.exists():
                    if self.path.stat().st_mode & 0o077:raise ValueError('private_ui_state_required')
                    with self.path.open() as stream:state=json.load(stream)
                    if state.get('version')!=1:raise ValueError('unknown_ui_state_version')
                else:state=dict(version=1,cards={},events={},deliveries={})
                before=json.dumps(state,sort_keys=True)
                yield state
                if json.dumps(state,sort_keys=True)!=before:self.writer(self.path,state)
            finally:fcntl.flock(lock,fcntl.LOCK_UN)

    @staticmethod
    def scope(turn):
        return tuple(getattr(turn,k) for k in ('app','profile','chat','user','session'))

    def create_choice(self,turn,buttons,*,message_id=None,card_id=None,active=True,route=None):
        if not isinstance(turn,TrustedTurn):raise ValueError('trusted_turn_required')
        card_id=card_id or digest([NAMESPACE,asdict(turn)])[:32]
        values={b['id']:b['label'] for b in buttons}
        if not values or len(values)!=len(buttons) or len(values)>3 or any(not isinstance(v,str) or not 0<len(v)<=5 or v.startswith(('/','!')) for v in values.values()):raise ValueError('invalid_buttons')
        with self.transaction() as state:
            existing=state['cards'].get(card_id)
            card=dict(turn=asdict(turn),buttons=values,revision=1,state='available',message_id=message_id,active=active,expires=self.clock()+86400,route=route or {})
            if existing:
                if existing['turn']!=card['turn'] or existing['buttons']!=values:raise ValueError('choice_conflict')
            else:
                state['cards'][card_id]=card
        return card_id

    def activate(self,card_id,message_id):
        with self.transaction() as state:
            c=state['cards'][card_id];c['active']=True;c['message_id']=message_id

    def card(self,card_id):
        with self.transaction() as state:return dict(state['cards'][card_id])

    def _choice_wire_path(self,card_id,*,create=False):
        if not re.fullmatch(r'[0-9a-f]{32}',card_id):raise ValueError('invalid_choice_snapshot_id')
        folder=self.path.with_name(self.path.name+'.cards')
        for path in (folder,*folder.parents):
            if path.is_symlink():raise ValueError('unsafe_ui_path')
        if create:folder.mkdir(mode=0o700,exist_ok=True)
        if folder.exists() and folder.stat().st_mode&0o077:raise ValueError('private_ui_state_required')
        return folder/(card_id+'.json')

    def _read_choice_wire(self,path):
        if path.is_symlink() or path.stat().st_mode&0o077:raise ValueError('private_ui_state_required')
        if path.stat().st_size>2*CHOICE_WIRE_BYTES+8192:raise ValueError('choice_snapshot_byte_budget')
        record=json.loads(path.read_text())
        if (not isinstance(record,dict) or type(record.get('version')) is not int or record['version']!=1
            or not isinstance(record.get('card_id'),str) or not re.fullmatch(r'[0-9a-f]{32}',record['card_id'])
            or not isinstance(record.get('turn'),dict) or type(record.get('revision')) is not int or record['revision']<1
            or type(record.get('expires')) not in (int,float) or (type(record['expires']) is float and not math.isfinite(record['expires']))
            or not isinstance(record.get('payload'),str) or len(record['payload'].encode())>CHOICE_WIRE_BYTES
            or not isinstance(record.get('payload_digest'),str) or not re.fullmatch(r'[0-9a-f]{64}',record['payload_digest'])):
            raise ValueError('invalid_choice_snapshot_record')
        try:TrustedTurn(**record['turn'])
        except (TypeError,ValueError):raise ValueError('invalid_choice_snapshot_record') from None
        return record

    def save_choice_wire(self,card_id,turn,payload):
        from feishu_result_cards import CardLimitExceeded
        if len(payload.encode())>CHOICE_WIRE_BYTES:raise CardLimitExceeded('choice_snapshot_byte_budget')
        with self.transaction() as state:
            card=state['cards'][card_id]
            if card['turn']!=asdict(turn) or card['expires']<self.clock():raise ValueError('choice_snapshot_binding')
            record=dict(version=1,card_id=card_id,turn=card['turn'],revision=card['revision'],expires=card['expires'],payload_digest=digest(['interactive',payload]),payload=payload)
            receipt=state['deliveries'].get(digest([NAMESPACE,card['turn'],'result']))
            if receipt and receipt['payload_digest']!=record['payload_digest']:raise ValueError('choice_snapshot_conflict')
            path=self._choice_wire_path(card_id,create=True)
            # Lazy expiry is confined to private wire snapshots; never alter the journal.
            removed=False
            for old in path.parent.glob('*.json'):
                if not re.fullmatch(r'[0-9a-f]{32}\.json',old.name):continue
                try:
                    if self._read_choice_wire(old)['expires']<self.clock():old.unlink();removed=True
                except (OSError,ValueError) as exc:
                    _callback_diagnostic('choice_snapshot_cleanup_exception',error=exc)
            if removed:
                fd=os.open(path.parent,os.O_RDONLY)
                try:os.fsync(fd)
                finally:os.close(fd)
            if path.exists():
                if self._read_choice_wire(path)!=record:raise ValueError('choice_snapshot_conflict')
            else:self.writer(path,record)

    def choice_wire(self,card_id):
        with self.transaction() as state:
            card=state['cards'][card_id];path=self._choice_wire_path(card_id)
            if card['expires']<self.clock() or not path.exists():return None
            record=self._read_choice_wire(path)
            expected=dict(version=1,card_id=card_id,turn=card['turn'],revision=card['revision'],expires=card['expires'])
            if any(record.get(k)!=v for k,v in expected.items()):raise ValueError('choice_snapshot_binding')
            payload=record['payload']
            if not isinstance(payload,str) or len(payload.encode())>CHOICE_WIRE_BYTES:raise ValueError('choice_snapshot_byte_budget')
            fingerprint=digest(['interactive',payload])
            receipt=state['deliveries'].get(digest([NAMESPACE,card['turn'],'result']),{})
            if record.get('payload_digest')!=fingerprint or receipt.get('payload_digest')!=fingerprint:raise ValueError('choice_snapshot_payload_identity')
            if receipt.get('status')!='delivered' or receipt.get('used_fallback') or receipt.get('message_id')!=card.get('message_id'):return None
            wire=json.loads(payload)
            if not isinstance(wire,dict) or wire.get('schema')!='2.0' or not isinstance(wire.get('body'),dict) or not isinstance(wire['body'].get('elements'),list):raise ValueError('invalid_choice_snapshot_wire')
            return wire

    def accept(self,card_id,revision,button_id,actor):
        with self.transaction() as state:
            c=state['cards'].get(card_id)
            if not c or not c['active'] or revision!=c['revision'] or button_id not in c['buttons'] or self.scope(actor)!=self.scope(TrustedTurn(**c['turn'])):
                return dict(status='rejected')
            if c['state']!='available':return dict(status='duplicate',event_id=c.get('event_id'))
            if c['expires']<self.clock():return dict(status='rejected',reason='expired')
            event_id='ui-'+digest([NAMESPACE,card_id,revision])[:40]
            c.update(state='selected',chosen_button_id=button_id,selected_at=time.strftime('%H:%M',time.localtime(self.clock())),event_id=event_id)
            state['events'][event_id]=dict(event_id=event_id,status='accepted',label=c['buttons'][button_id],turn=c['turn'],card_id=card_id,route=c.get('route',{}),gate=1)
            return dict(status='accepted',event_id=event_id)

    def text_replied(self,actor):
        closed=[]
        with self.transaction() as state:
            for cid,c in state['cards'].items():
                if c['active'] and c['state']=='available' and c['expires']>=self.clock() and self.scope(actor)==self.scope(TrustedTurn(**c['turn'])):
                    c['state']='text_replied';closed.append(cid)
        return closed

    def claim(self,event_id,*,owner_pid=None):
        with self.transaction() as state:
            event=state['events'].get(event_id)
            if not event or event['status']!='accepted':return None
            event.update(status='dispatching',owner_pid=owner_pid or os.getpid())
            return dict(event)

    def settle(self,event_id,status):
        if status not in ('processed','unknown'):raise ValueError('invalid_event_outcome')
        with self.transaction() as state:state['events'][event_id]['status']=status

    def event_status(self,event_id):
        with self.transaction() as state:return state['events'][event_id]['status']

    def native_prepared(self,event_id,session_id,input_owner):
        with self.transaction() as state:
            e=state['events'][event_id]
            if e['status']!='dispatching':raise NativeAcceptanceUnknown('event_not_claimed')
            e.update(status='native_prepared',native=dict(session_id=session_id,input_owner=input_owner))

    def native_admitted(self,event_id):
        with self.transaction() as state:
            e=state['events'][event_id]
            if e['status']!='native_prepared':raise NativeAcceptanceUnknown('native_fence_missing')
            e['status']='native_admitted'

    def pending_events(self):
        with self.transaction() as state:
            return [dict(e) for e in state['events'].values() if e['status'] not in ('processed','native_admitted')]

    def reconcile_event(self,event_id,query):
        with self.transaction() as state:
            e=state['events'][event_id];status=e['status']
            if status in ('processed','native_admitted','accepted'):return status
            native=e.get('native')
            receipt=None
            if native:
                try:receipt=query(native['session_id'],native['input_owner'])
                except Exception:receipt=None
                if receipt is True:
                    e['status']='native_admitted';return e['status']
            try:os.kill(e.get('owner_pid',os.getpid()),0)
            except ProcessLookupError:pass
            except (PermissionError,OSError):return status
            else:return status # absence alone cannot replay a live background task
            if native:
                e['status']='accepted' if receipt is False else 'unknown'
            elif status=='dispatching' and e.get('gate')==1:
                # Mandatory gate is journaled before any model/business execution.
                e['status']='accepted'
            else:e['status']='unknown'
            return e['status']

    def begin_delivery(self,turn,payload_digest,*,slot='result'):
        if slot not in ('result','progress','evidence_file'):raise ValueError('invalid_delivery_slot')
        key=digest([NAMESPACE,asdict(turn),slot])
        with self.transaction() as state:
            if key not in state['deliveries']:
                state['deliveries'][key]=dict(status='pending',uuid=key[:40],message_id=None,payload_digest=payload_digest)
            if state['deliveries'][key]['payload_digest']!=payload_digest:raise ValueError('turn_delivery_payload_conflict')
            return dict(state['deliveries'][key])

    def delivery_state(self,turn,payload_digest,status,*,message_id=None,slot='result'):
        if status not in ('attempting','fallback_attempting','unknown','fallback_unknown','delivered','failed'):raise ValueError('invalid_delivery_status')
        key=digest([NAMESPACE,asdict(turn),slot])
        with self.transaction() as state:
            d=state['deliveries'][key]
            if d['payload_digest']!=payload_digest:raise ValueError('turn_delivery_payload_conflict')
            d['status']=status
            if message_id:d['message_id']=message_id

    def peek_delivery(self,turn,slot='result'):
        with self.transaction() as state:return dict(state['deliveries'].get(digest([NAMESPACE,asdict(turn),slot]),{}))

    def delivery_claim(self,turn,payload_digest,slot,status,expected):
        with self.transaction() as state:
            d=state['deliveries'][digest([NAMESPACE,asdict(turn),slot])]
            if d['payload_digest']!=payload_digest:raise ValueError('turn_delivery_payload_conflict')
            if d['status']!=expected:return False
            d['status']=status
            if status=='fallback_attempting':d['used_fallback']=True
            return True


def callback_value(value):
    keys={'namespace','card_id','revision','button_id'}
    if not isinstance(value,dict) or set(value)!=keys or value['namespace']!=NAMESPACE or type(value['revision']) is not int or not all(isinstance(value[k],str) and value[k] for k in ('card_id','button_id')):return None
    return dict(value)


def mode_enabled(turn,chat_type,env):
    if not isinstance(turn,TrustedTurn) or turn.profile!='default':return False
    mode=env.get('HERMES_FEISHU_UI_MODE','legacy')
    if mode=='enabled':return True
    if mode=='test':
        targets={x.strip() for x in env.get('HERMES_FEISHU_UI_TEST_CHAT_IDS','').split(',') if x.strip()}
        return chat_type=='group' and turn.chat in targets
    return False


class NativeAcceptanceUnknown(RuntimeError):pass


def native_admission_gate(store,event_id,session_id,input_owner,row,append,query):
    store.native_prepared(event_id,session_id,input_owner)
    try:
        append(session_id,row)
        if query(session_id,input_owner) is not True:raise NativeAcceptanceUnknown('native_receipt_missing')
        store.native_admitted(event_id)
    except Exception as exc:
        store.settle(event_id,'unknown')
        raise NativeAcceptanceUnknown('native_acceptance_unknown') from exc


_ACK_ONLY_TEXTS=frozenset({
    '收到','收到。','收到!','收到！','已收到','已收到。','已收到！',
    '好的，收到','好的,收到','好的收到','收到，正在处理','收到，处理中',
    'ack','ack_only','received',
})


def _extract_payload_text(kind,payload):
    if not isinstance(payload,str) or not payload.strip():return ''
    if kind=='text':
        try:obj=json.loads(payload)
        except ValueError:return payload
        if isinstance(obj,dict):
            return obj.get('text','') if isinstance(obj.get('text'),str) else ''
        return payload
    if kind=='post':
        try:obj=json.loads(payload)
        except ValueError:return payload
        if not isinstance(obj,dict):return payload
        chunks=[]
        def walk(node):
            if isinstance(node,dict):
                for k in ('title','text'):
                    if isinstance(node.get(k),str):chunks.append(node[k])
                for v in node.values():walk(v)
            elif isinstance(node,list):
                for item in node:walk(item)
        walk(obj)
        return ''.join(chunks)
    return payload


def _validate_final_slot_payload(kind,payload):
    """Ensure final result slot never marks empty or ack-only payloads as delivered."""
    if not isinstance(payload,str) or not payload.strip():
        return 'empty_final_body','empty'
    if kind in ('text','post'):
        extracted=_extract_payload_text(kind,payload)
        if not extracted.strip():
            return 'empty_final_body','empty'
        if kind=='text' and ' '.join(extracted.strip().split()).lower() in _ACK_ONLY_TEXTS:
            return 'ack_only_not_final','ack'
    return None,'final'


async def deliver_once(store,turn,kind,payload,send,readback,*,fallback=None,slot='result'):
    if slot=='result':
        err_reason,delivery_kind=_validate_final_slot_payload(kind,payload)
        if err_reason is not None:
            return dict(status='failed',reason=err_reason,delivery_kind=delivery_kind,delivered=False)
    fingerprint=digest([kind,payload]);d=store.begin_delivery(turn,fingerprint,slot=slot)
    if d['status']=='delivered':return d
    if d['status'] in ('attempting','unknown','fallback_attempting','fallback_unknown'):
        try:receipt=await readback(d)
        except Exception:receipt=None
        if receipt and receipt.get('status')=='delivered':
            store.delivery_state(turn,fingerprint,'delivered',message_id=receipt['message_id'],slot=slot)
        else:store.delivery_state(turn,fingerprint,'fallback_unknown' if d['status'].startswith('fallback') else 'unknown',slot=slot)
        return store.peek_delivery(turn,slot)
    quote=not bool(store.peek_delivery(turn,'progress').get('status') in ('attempting','unknown','delivered')) if slot=='result' else True
    if d['status']=='pending':
        if not store.delivery_claim(turn,fingerprint,slot,'attempting','pending'):return dict(status='unknown')
        try:receipt=await send(kind,payload,d['uuid'],quote)
        except Exception:receipt=dict(status='unknown')
        status=receipt.get('status','unknown')
        if status not in ('delivered','failed'):status='unknown'
        store.delivery_state(turn,fingerprint,status,message_id=receipt.get('message_id'),slot=slot)
        if status=='unknown':
            try:found=await readback(store.peek_delivery(turn,slot))
            except Exception:found=None
            if found and found.get('status')=='delivered':store.delivery_state(turn,fingerprint,'delivered',message_id=found['message_id'],slot=slot)
        if status!='failed':return store.peek_delivery(turn,slot)
    if fallback is not None and slot=='result':
        if not store.delivery_claim(turn,fingerprint,slot,'fallback_attempting','failed'):return store.peek_delivery(turn,slot)
        fallback_kind,fallback_payload=fallback if isinstance(fallback,tuple) else ('text',fallback)
        try:receipt=await send(fallback_kind,fallback_payload,d['uuid']+'f',quote)
        except Exception:receipt=dict(status='unknown')
        # A failed fallback is terminal: never allocate another result.
        status='delivered' if receipt.get('status')=='delivered' else 'fallback_unknown'
        store.delivery_state(turn,fingerprint,status,message_id=receipt.get('message_id'),slot=slot)
    return store.peek_delivery(turn,slot)


CURRENT=ContextVar('assisthub_feishu_ui_turn',default=None)
REQUEST_GUIDANCE='''本请求的 Lark 呈现：普通回复最多 3 段，每段最多 3 句，最多一处加粗，不用标题、列表或装饰 emoji，最多问一个问题。保留事实；复杂结果用 present_result 提交语义数据，提交后不要重复复述卡片。present_result 只暂存呈现，不执行业务、不授权、不发送。三个及以上同属性并列条目或需要选择时用卡；只有确已存在的文档才提供 detail_document_url。按钮写明确动作，最多三个。'''


@dataclass(frozen=True)
class BoundTurn:
    adapter: object
    source: object
    turn: TrustedTurn
    session_key: str
    store: UiStore


def ui_env():
    # Native profile-scoped config. Never inspect credentials or identity env vars.
    from agent.secret_scope import get_secret
    return {k:get_secret(k) or '' for k in ('HERMES_FEISHU_UI_MODE','HERMES_FEISHU_UI_TEST_CHAT_IDS')}


def bind_turn(adapter,source,session_id,turn_id,root_message_id,*,env=None):
    if not adapter or getattr(getattr(source,'platform',None),'value',None)!='feishu':return None
    identity=adapter._canonicalize(source)
    if not identity or identity.transport_inferred or identity.adapter() is not adapter or identity.transport_profile!='default' or identity.runtime_profile!='default':return None
    try:turn=TrustedTurn(str(adapter._app_id or ''),identity.runtime_profile,str(source.chat_id or ''),str(source.user_id or ''),str(session_id or ''),str(turn_id or ''),str(root_message_id or ''))
    except (ValueError,AttributeError):return None
    if not mode_enabled(turn,source.chat_type,ui_env() if env is None else env):return None
    return BoundTurn(adapter,source,turn,adapter._source_session_key(source),UiStore(identity.runtime_home/'feishu_ui_state.json'))


def _memory(bound):
    turns=bound.adapter.__dict__.setdefault('_assisthub_ui_turns',{})
    key=digest(asdict(bound.turn))
    if key not in turns:
        turns[key]=dict(view=None,finished=False,progress=None,plain_issues=[],bound=bound)
    return turns[key]


def present_result(args,**kwargs):
    bound=CURRENT.get()
    if bound is None:return json.dumps(dict(status='unavailable'))
    from feishu_result_cards import validate_result,should_present
    try:
        view=validate_result(args)
        if not should_present(view):return json.dumps(dict(status='ordinary_reply_required'))
        memory=_memory(bound)
        if memory['finished']:return json.dumps(dict(status='consumed'))
        memory['view']=view
        memory.pop('evidence_delivery',None)
        memory.pop('uncovered',None)
        return json.dumps(dict(status='staged'),ensure_ascii=False)
    except ValueError as exc:return json.dumps(dict(status='invalid',reason=str(exc)))


def register_tool(registry):
    # Registry + per-request check_fn keeps this presentation-only tool out of CLI,
    # detached workers and other profiles even if a broad toolset is enabled.
    text=dict(type='string')
    row=dict(type='object',additionalProperties=False,required=['id','title','status_class','status_text'],properties={k:text for k in ('id','title','subtitle','tile','status_class','status_text','source_url')})
    group=dict(type='object',additionalProperties=False,required=['id','rows'],properties=dict(id=text,title=text,rows=dict(type='array',items=row)))
    button=dict(type='object',additionalProperties=False,required=['id','label','kind'],properties={k:text for k in ('id','label','kind')})
    schema=dict(name='present_result',description='暂存本请求语义结果，最终发送一次；不执行业务。',parameters=dict(type='object',additionalProperties=False,required=['conclusion','groups'],properties=dict(conclusion=text,groups=dict(type='array',items=group),question=text,buttons=dict(type='array',maxItems=3,items=button),detail_document_url=text)))
    def available():return CURRENT.get() is not None
    # Per-turn context must never be cached as profile-wide availability.
    if registry.__class__.__module__=='tools.registry':
        from tools.registry import no_cache_check_fn
        available=no_cache_check_fn(available)
    names=registry.get_all_tool_names() if hasattr(registry,'get_all_tool_names') else ()
    if 'present_result' not in names:
        registry.register(name='present_result',toolset='assisthub-ui',schema=schema,handler=present_result,check_fn=available)
    if 'present_evidence' not in names:
        registry.register(**evidence_tool_spec())


def validate_plain(text):
    # Bounded diagnostics, never truncate/omit facts or invoke a second model.
    issues=[]
    if not isinstance(text,str) or not text.strip():
        issues.append('empty')
        return (text if isinstance(text,str) else ''),issues
    parts=re.split(r'\n\s*\n',text.strip())
    if len(parts)>3:issues.append('paragraphs')
    if any(len(re.findall(r'[。！？.!?](?:\s|$|[^0-9])',p))>3 for p in parts):issues.append('sentences')
    if text.count('**')>2:issues.append('emphasis')
    if re.search(r'(?m)^\s*(?:#{1,6}\s|[-*+]\s|\d+[.)]\s)',text):issues.append('heading_or_list')
    if text.count('？')+text.count('?')>1:issues.append('questions')
    if any(0x1f000<=ord(c)<=0x1faff for c in text):issues.append('emoji')
    return text,issues


def restart_text(adapter,source,old,*,env=None):
    b=bind_turn(adapter,source,'shutdown','shutdown',getattr(source,'message_id',None) or 'shutdown',env=env)
    return '秘秘要重启一下，手上的事会中断。回来后发任意消息，我接着做。' if b else old


async def native_send(bound,kind,payload,uuid,quote):
    adapter=bound.adapter;source=bound.source
    if not getattr(adapter,'_client',None):return dict(status='failed')
    thread=getattr(source,'thread_id',None)
    if quote:
        body=adapter._build_reply_message_body(content=payload,msg_type=kind,reply_in_thread=bool(thread),uuid_value=uuid)
        request=adapter._build_reply_message_request(bound.turn.root_message_id,body)
        response=await adapter._run_blocking(adapter._client.im.v1.message.reply,request)
    else:
        body=adapter._build_create_message_body(receive_id=thread or bound.turn.chat,msg_type=kind,content=payload,uuid_value=uuid)
        request=adapter._build_create_message_request('thread_id' if thread else 'chat_id',body)
        response=await adapter._run_blocking(adapter._client.im.v1.message.create,request)
    if response is None:return dict(status='unknown')
    if adapter._response_succeeded(response):
        mid=adapter._extract_response_field(response,'message_id')
        return dict(status='delivered',message_id=mid) if mid else dict(status='unknown')
    # Server errors/rate limits are not proof that the create wasn't committed.
    # SDK code is a Lark business code, not the HTTP status. Timeouts and
    # unclassified responses remain unknown and cannot authorize a fallback.
    status=getattr(getattr(response,'raw',None),'status_code',None)
    return dict(status='failed' if status in (400,401,403,404,405,413,415,422) else 'unknown')


async def native_readback(bound,slot):
    # im.get cannot prove absence by UUID. Without a known native message ID,
    # retain unknown; never substitute a list of other recent messages as proof.
    mid=slot.get('message_id')
    if not mid:return None
    from lark_oapi.api.im.v1 import GetMessageRequest
    request=GetMessageRequest.builder().message_id(mid).build()
    response=await bound.adapter._run_blocking(bound.adapter._client.im.v1.message.get,request)
    if bound.adapter._response_succeeded(response):return dict(status='delivered',message_id=mid)
    return None


async def native_patch(bound,mid,card):
    from lark_oapi.api.im.v1 import PatchMessageRequest,PatchMessageRequestBody
    request=(PatchMessageRequest.builder().message_id(mid).request_body(PatchMessageRequestBody.builder().content(json.dumps(card,ensure_ascii=False)).build()).build())
    response=await bound.adapter._run_blocking(bound.adapter._client.im.v1.message.patch,request)
    return bound.adapter._response_succeeded(response)


async def progress_card(bound,tasks,*,finished=False,warning=False):
    import asyncio
    from feishu_task_cards import Turn
    m=_memory(bound)
    if m['finished']:return dict(status='suppressed')
    turn=m['progress']
    if turn is None:turn=m['progress']=Turn(ui=True)
    turn.lock=turn.lock or asyncio.Lock()
    async with turn.lock:
        if turn.finished:return dict(status='suppressed')
        turn.update(tasks)
        d=bound.store.peek_delivery(bound.turn,'progress')
        # Native cleanup runs even when no visible tool ever ran. Only an
        # executing soft-timeout warning may create a card without steps.
        if not turn.steps and not warning and not d:
            if finished:turn.finish('complete')
            return dict(status='suppressed')
        if finished:
            outcome='failed' if any(s['status']=='in_progress' for s in turn.steps.values()) else 'complete'
            turn.finish(outcome)
        card=turn.card(finished=finished)
        if card is None and warning:
            from feishu_task_cards import build_ui_card
            card=build_ui_card([],False,0)
        if card is None:return dict(status='suppressed')
        if warning:
            phrase='这件事比预想的慢，我还在做，好了告诉你。'
            card['body']['elements'][0]['header']['title']['content']=phrase
            card['config']['summary']['content']=phrase
        if d.get('status') in ('attempting','unknown'):
            receipt=await native_readback(bound,d)
            if receipt:
                bound.store.delivery_state(bound.turn,d['payload_digest'],'delivered',message_id=receipt['message_id'],slot='progress')
                d=bound.store.peek_delivery(bound.turn,'progress')
            else:return dict(status='unknown')
        if d.get('status')=='delivered':
            if await native_patch(bound,d['message_id'],card):return d
            return dict(status='unknown',message_id=d['message_id']) # never recreate after edit failure
        if d:return d # known failed progress doesn't get a text bubble
        return await deliver_once(bound.store,bound.turn,'interactive',json.dumps(card,ensure_ascii=False),lambda *a:native_send(bound,*a),lambda slot:native_readback(bound,slot),slot='progress')


def plain_payload(bound,text):
    formatted=getattr(bound.adapter,'format_message',lambda value:value)(text)
    builder=getattr(bound.adapter,'_build_outbound_payload',None)
    if builder:return builder(formatted,prefer_post=bool(re.search(r'\*\*|^#|`',formatted)))
    return 'text',json.dumps(dict(text=text),ensure_ascii=False)


def semantic_plain(view):
    # A failed/oversize card must not reduce all its attention rows to an LLM tail.
    # Preserve every supplied fact; this exceptional long plain path is explicitly
    # outside the ordinary three-paragraph formatting gate.
    lines=[view.conclusion]
    for group in view.groups:
        if group.title:lines.append(group.title)
        for row in group.rows:
            lines.append(' · '.join(v for v in (row.title,row.subtitle,row.status_text,row.source_url) if v))
    if view.detail_document_url:lines.append(view.detail_document_url)
    if view.question:lines.append(view.question)
    return '\n'.join(lines)


async def final_card(bound,text):
    from feishu_result_cards import render_result,CardLimitExceeded,DetailDocumentRequired
    m=_memory(bound)
    if m['finished']:return bound.store.peek_delivery(bound.turn) or dict(status='unknown')
    await prepare_evidence_file(bound)
    text,issues=validate_plain(text);m['plain_issues']=issues
    kind,payload=plain_payload(bound,text);fallback=(kind,payload);cid=None
    view=m['view']
    if view:
        fallback=plain_payload(bound,semantic_plain(view))
        try:
            capabilities={}
            if view.buttons:
                cid=bound.store.create_choice(bound.turn,[asdict(b) for b in view.buttons],active=False,route=dict(session_key=bound.session_key,thread_id=getattr(bound.source,'thread_id',None),chat_type=bound.source.chat_type))
                capabilities=dict(card_id=cid,revision=1)
            card=render_result(view,capabilities=capabilities)
            kind,payload='interactive',json.dumps(card,ensure_ascii=False)
            if cid:
                try:bound.store.save_choice_wire(cid,bound.turn,payload)
                except (OSError,ValueError) as exc:
                    _callback_diagnostic('choice_snapshot_save_exception',error=exc)
                    cid=None;kind,payload=fallback # No card send was attempted; preserve every semantic fact.
        except (CardLimitExceeded,DetailDocumentRequired):
            m['uncovered']='complex_list_requires_existing_document';cid=None
            kind,payload=fallback
    if m['progress'] and not m['progress'].finished:await progress_card(bound,[],finished=True)
    # Mark finished before awaiting the native send: late progress cannot create.
    m['finished']=True
    try:
        result=await deliver_once(bound.store,bound.turn,kind,payload,lambda *a:native_send(bound,*a),lambda slot:native_readback(bound,slot),fallback=fallback if kind=='interactive' else None)
    except ValueError:
        result=bound.store.peek_delivery(bound.turn) or dict(status='unknown')
    if cid and result.get('status')=='delivered' and not result.get('used_fallback'):
        bound.store.activate(cid,result['message_id'])
    return result


def send_result(d):
    from gateway.platforms.base import SendResult
    return SendResult(success=d.get('status')=='delivered',message_id=d.get('message_id'),error=None if d.get('status')=='delivered' else 'assisthub_ui_'+d.get('status','unknown'),retryable=False)


def native_gate_for_turn(runner,event,prepared):
    b=getattr(event,'_assisthub_ui',None)
    if not str(event.message_id or '').startswith('ui-'):return
    if not b:raise NativeAcceptanceUnknown('ui_host_binding_missing')
    if not getattr(event,'_gateway_active_turn_token',None) or getattr(event,'_gateway_active_turn_session_key',None)!=b.session_key:
        b.store.settle(str(event.message_id),'unknown')
        raise NativeAcceptanceUnknown('native_resume_marker_missing')
    # Native user row + readback uses the native store and owner namespace.
    # This must run before _run_agent, not after handle_message schedules it.
    row=runner._hmwa_user_transcript_entry(event,prepared,time.time())
    native_admission_gate(b.store,str(event.message_id),prepared.persistence_session_id,prepared.persistence_owner,row,runner.session_store.append_to_transcript,runner.session_store.has_input_owner)


def _current_session(adapter,source):
    if adapter._canonicalize(source) is None:return None
    key=adapter._source_session_key(source)
    entry=adapter.gateway_runner.session_store.lookup_by_session_key(key)
    return getattr(entry,'session_id',None)


@asynccontextmanager
async def _callback_bound(adapter,card,operator):
    profile=await adapter._resolve_sender_profile(operator)
    route=card.get('route',{});old=TrustedTurn(**card['turn'])
    source=adapter.build_source(chat_id=old.chat,chat_name=old.chat,chat_type=route.get('chat_type',''),user_id=profile['user_id'],user_name=profile['user_name'],thread_id=route.get('thread_id'),user_id_alt=profile['user_id_alt'])
    source.message_id=old.root_message_id
    identity=adapter._canonicalize(source)
    if not identity or identity.transport_inferred or identity.adapter() is not adapter or identity.transport_profile!='default' or identity.runtime_profile!='default':
        _callback_diagnostic('reject_native_binding',status='rejected');yield None;return
    scope=getattr(adapter.gateway_runner,'_profile_scope_for_source',lambda source:nullcontext())
    # Keep the native scope through acceptance/dispatch so created tasks inherit it.
    with scope(source):
        sid=_current_session(adapter,source)
        b=bind_turn(adapter,source,sid,old.turn,old.root_message_id)
        if not b:
            _callback_diagnostic('reject_native_binding',status='rejected')
        elif UiStore.scope(b.turn)!=UiStore.scope(old):
            _callback_diagnostic('reject_actor_scope',status='rejected');b=None
        elif b.session_key!=route.get('session_key'):
            _callback_diagnostic('reject_session_route',status='rejected');b=None
        yield b


def selected_card(bound,card):
    from feishu_result_cards import render_result
    cid=digest([NAMESPACE,asdict(bound.turn)])[:32]
    wire=bound.store.choice_wire(cid)
    if wire is not None:
        disable_choice_wire(wire,card,cid)
        return wire
    view=_memory(bound).get('view')
    if view is None:return None # GetMessage is a lossy projection, not a recovery wire.
    return render_result(view,choice=card,capabilities=dict(card_id=cid,revision=card['revision']))


async def update_choice(bound,cid):
    try:
        card=bound.store.card(cid);wire=selected_card(bound,card)
        if wire is None:
            _callback_diagnostic('choice_restore_unavailable',status='unknown');return None
        if not card.get('message_id') or not await native_patch(bound,card['message_id'],wire):
            _callback_diagnostic('choice_patch',status='unknown');return None
        _callback_diagnostic('choice_patch',status='updated')
        return wire
    except (OSError,ValueError,KeyError,TypeError) as exc:
        _callback_diagnostic('choice_update_exception',error=exc);return None


def disable_choice_wire(wire,card,cid):
    from feishu_card_style import plain,icon
    from feishu_result_cards import card_metrics,CardLimitExceeded
    def walk(node):
        if isinstance(node,dict):
            for behavior in node.get('behaviors',[]):
                value=callback_value(behavior.get('value'))
                if value and value['card_id']==cid:
                    node['disabled']=True
                    node['disabled_tips']=dict(tag='plain_text',content='已经选过了')
                    label=node['elements'][0]
                    if card['state']=='selected' and value['button_id']==card['chosen_button_id']:
                        label['icon']=icon('done_outlined',label['text']['text_color'])
                    else:
                        label['text']['text_color']='default'
                        node['background_style']='cus-group'
            for value in list(node.values()):walk(value)
        elif isinstance(node,list):
            for value in node:walk(value)
    walk(wire)
    # Replace only our exact state footer; preserve all original result facts.
    elements=wire['body']['elements']
    elements[:]=[e for e in elements if not (e.get('tag')=='div' and (e.get('text',{}).get('content')=='已在对话中回复' or re.fullmatch(r'已选择 · \d{2}:\d{2}',e.get('text',{}).get('content',''))))]
    note='已选择 · '+card['selected_at'] if card['state']=='selected' else '已在对话中回复'
    elements.append(plain(note,size='cus-sub',color='cus-text-3'))
    if card_metrics(wire)['components']>200:raise CardLimitExceeded('selected_card_component_budget')


async def accept_callback(adapter,data):
    from types import SimpleNamespace
    event=getattr(data,'event',None);value=callback_value(getattr(getattr(event,'action',None),'value',None))
    if value is None:
        raw=getattr(getattr(event,'action',None),'value',None)
        if isinstance(raw,dict) and raw.get('namespace')==NAMESPACE:_callback_diagnostic('reject_value',status='rejected')
        return dict(status='rejected')
    # Journal path is profile-scoped native runtime home, not callback-controlled.
    if getattr(adapter,'_owner_profile',None) not in (None,'default'):
        _callback_diagnostic('reject_profile',status='rejected');return dict(status='rejected')
    store=adapter_store(adapter)
    try:card=store.card(value['card_id'])
    except (KeyError,OSError,ValueError) as exc:
        _callback_diagnostic('reject_journal_lookup',status='rejected',error=exc);return dict(status='rejected')
    turn=TrustedTurn(**card['turn']);ctx=getattr(event,'context',None);operator=getattr(event,'operator',None)
    if getattr(getattr(data,'header',None),'app_id',None)!=turn.app:
        _callback_diagnostic('reject_app',status='rejected');return dict(status='rejected')
    if getattr(ctx,'open_chat_id',None)!=turn.chat:
        _callback_diagnostic('reject_chat',status='rejected');return dict(status='rejected')
    if getattr(ctx,'open_message_id',None)!=card.get('message_id'):
        _callback_diagnostic('reject_message',status='rejected');return dict(status='rejected')
    if not adapter._is_interactive_operator_authorized(getattr(operator,'open_id','')):
        _callback_diagnostic('reject_operator_authorization',status='rejected');return dict(status='rejected')
    try:
        async with _callback_bound(adapter,card,operator) as b:
            if not b:return dict(status='rejected')
            result=b.store.accept(value['card_id'],value['revision'],value['button_id'],b.turn)
            _callback_diagnostic('decision',status=result['status'])
            if result['status'] in ('accepted','duplicate'):
                eid=result.get('event_id')
                if eid:adapter._submit_on_loop(adapter._loop,dispatch_accepted(b,eid))
                adapter._submit_on_loop(adapter._loop,update_choice(b,value['card_id']))
                try:result['card']=selected_card(b,b.store.card(value['card_id']))
                except (OSError,ValueError):result['card']=None # business admission is already durable
            return result
    except Exception as exc:
        _callback_diagnostic('binding_exception',error=exc);raise



async def dispatch_accepted(bound,event_id):
    from gateway.platforms.base import MessageEvent,MessageType
    runner=bound.adapter.gateway_runner
    status=bound.store.reconcile_event(event_id,runner.session_store.has_input_owner)
    if status!='accepted':return status
    event=bound.store.claim(event_id)
    if event is None:return bound.store.event_status(event_id)
    # Native ordinary TEXT. Server label is never a slash command or approval.
    source=bound.source
    incoming=MessageEvent(text=event['label'],message_type=MessageType.TEXT,source=source,message_id=event_id,channel_prompt=bound.adapter._resolve_channel_prompt(bound.turn.chat))
    try:await bound.adapter._handle_message_with_guards(incoming)
    except Exception:
        bound.store.settle(event_id,'unknown')
        return 'unknown'
    # handle_message may only have scheduled a native background task. No success
    # receipt is inferred here; native gate/final boundary record the actual state.
    return bound.store.event_status(event_id)


async def recover_adapter(adapter):
    from types import SimpleNamespace
    if getattr(adapter,'_owner_profile',None) not in (None,'default'):return
    store=adapter_store(adapter)
    if not store.path.exists():return
    for e in store.pending_events():
        if e['turn']['app']!=getattr(adapter,'_app_id',None):continue
        card=store.card(e['card_id'])
        async with AsyncExitStack() as scope:
            try:
                b=await scope.enter_async_context(_callback_bound(adapter,card,SimpleNamespace(open_id=e['turn']['user'],user_id=None,union_id=None)))
            except Exception as exc:
                _callback_diagnostic('recovery_binding_exception',error=exc)
                continue
            if not b:continue # obsolete session/route remains pending; never misroute
            await dispatch_accepted(b,e['event_id'])


def adapter_store(adapter):
    from hermes_constants import get_hermes_home
    return UiStore(get_hermes_home()/'feishu_ui_state.json')


def install_adapter(cls):
    import asyncio
    import functools
    if cls.__dict__.get('_assisthub_ui_installed'):return
    old_callback=cls._on_card_action_trigger
    @functools.wraps(old_callback)
    def callback(self,data):
        value=getattr(getattr(getattr(data,'event',None),'action',None),'value',None)
        if not isinstance(value,dict) or value.get('namespace')!=NAMESPACE:return old_callback(self,data)
        _callback_diagnostic('arrival',operator=getattr(data.event,'operator',None))
        result=dict(status='unknown')
        if self._loop_accepts_callbacks(self._loop):
            try:
                # SDK executes this on its callback thread. Never block the native
                # event loop waiting for itself, never cancel an uncertain acceptance.
                try:same_loop=asyncio.get_running_loop() is self._loop
                except RuntimeError:same_loop=False
                _callback_diagnostic('loop',same_loop=same_loop)
                if not same_loop:result=asyncio.run_coroutine_threadsafe(accept_callback(self,data),self._loop).result(timeout=2)
            except Exception as exc:_callback_diagnostic('dispatch_exception',error=exc)
        else:_callback_diagnostic('loop_unavailable')
        _callback_diagnostic('response',status=result['status'])
        from lark_oapi.event.callback.model.p2_card_action_trigger import CallBackToast
        response=self._card_response(result.get('card'))
        if response is not None:
            toast=CallBackToast();toast.type='info'
            toast.content='已过期，请重新发起' if result.get('reason')=='expired' else {'accepted':'已接纳','duplicate':'已经选过了','rejected':'没送到，再点一次'}.get(result['status'],'正在核对，请稍候')
            response.toast=toast
        return response
    cls._on_card_action_trigger=callback
    old_inbound=cls._dispatch_inbound_event
    @functools.wraps(old_inbound)
    async def inbound(self,event):
        if getattr(getattr(event,'message_type',None),'value',None)=='text' and not str(event.text or '').startswith(('/','!')) and not str(event.message_id or '').startswith('ui-'):
            scope=getattr(getattr(self,'gateway_runner',None),'_profile_scope_for_source',lambda source:nullcontext())
            with scope(event.source):
                sid=_current_session(self,event.source)
                b=bind_turn(self,event.source,sid,str(event.message_id or ''),getattr(event.source,'message_id',None) or str(event.message_id or ''))
                if b:
                    for cid in b.store.text_replied(b.turn):
                        try:
                            c=b.store.card(cid)
                            from dataclasses import replace
                            await update_choice(replace(b,turn=TrustedTurn(**c['turn'])),cid)
                        except Exception:pass # UI sync failure doesn't lose the native text
                return await old_inbound(self,event)
        return await old_inbound(self,event)
    cls._dispatch_inbound_event=inbound
    for name in ('send','edit_message'):
        old=getattr(cls,name)
        def wrap(old):
            @functools.wraps(old)
            async def quiet(self,*args,**kwargs):
                b=CURRENT.get()
                if b and b.adapter is self:return send_result(dict(status='surface_suppressed'))
                return await old(self,*args,**kwargs)
            return quiet
        setattr(cls,name,wrap(old))
    old_enabled=cls.native_task_cards_enabled
    cls.native_task_cards_enabled=lambda self:True if CURRENT.get() and CURRENT.get().adapter is self else old_enabled(self)
    old_progress=cls.send_native_task_card_progress
    async def progress(self,chat_id,tasks,**kwargs):
        b=CURRENT.get()
        if not b or b.adapter is not self:return await old_progress(self,chat_id,tasks,**kwargs)
        if chat_id!=b.turn.chat:return send_result(dict(status='target_refused'))
        return send_result(await progress_card(b,tasks))
    cls.send_native_task_card_progress=progress
    old_stop=cls.stop_native_task_card_progress
    async def stop(self,chat_id,**kwargs):
        b=CURRENT.get()
        if not b or b.adapter is not self:return await old_stop(self,chat_id,**kwargs)
        if chat_id==b.turn.chat:await progress_card(b,[],finished=True)
    cls.stop_native_task_card_progress=stop
    if hasattr(cls,'connect'):
        old_connect=cls.connect
        @functools.wraps(old_connect)
        async def connect(self,*args,**kwargs):
            result=await old_connect(self,*args,**kwargs)
            if result:self._submit_on_loop(self._loop,recover_adapter(self))
            return result
        cls.connect=connect
    cls._assisthub_ui_installed=True


def install_base(cls):
    import functools
    if cls.__dict__.get('_assisthub_ui_installed'):return
    old=cls.send_final_ledgered
    @functools.wraps(old)
    async def final(self,event,session_key,text_content,metadata,*,reply_to,is_ephemeral_response=False):
        b=getattr(event,'_assisthub_ui',None)
        if not b or is_ephemeral_response:return await old(self,event,session_key,text_content,metadata,reply_to=reply_to,is_ephemeral_response=is_ephemeral_response)
        delivery=self._final_delivery_adapter(event.source)
        if delivery is not b.adapter:return send_result(dict(status='target_refused')),delivery
        terminal=str(getattr(event,'ledger_message_id',None) or event.message_id or '')
        for memory in delivery.__dict__.get('_assisthub_ui_turns',{}).values():
            candidate=memory['bound']
            if candidate.turn.turn==terminal and UiStore.scope(candidate.turn)==UiStore.scope(b.turn):b=candidate;break
        d=await final_card(b,text_content)
        if str(event.message_id or '').startswith('ui-') and b.store.event_status(str(event.message_id))=='native_admitted':b.store.settle(str(event.message_id),'processed')
        return send_result(d),delivery
    cls.send_final_ledgered=final
    cls._assisthub_ui_installed=True


def ensure_tool_registered():
    from tools.registry import registry
    names=registry.get_all_tool_names()
    if 'present_result' not in names or 'present_evidence' not in names:register_tool(registry)


def install_turn(cls):
    import functools
    import inspect
    if cls.__dict__.get('_assisthub_ui_installed'):return
    old_prepare=cls._hmwa_prepare_turn
    @functools.wraps(old_prepare)
    async def prepare(self,event,source,session_entry,session_key,quick,generation):
        prepared,tokens=await old_prepare(self,event,source,session_entry,session_key,quick,generation)
        if prepared is not None and not isinstance(prepared,str):
            b=bind_turn(self._delivery_adapter_for(source),source,prepared.persistence_session_id,str(event.message_id or ''),getattr(source,'message_id',None) or str(event.message_id or ''))
            if b:event._assisthub_ui=b
        return prepared,tokens
    cls._hmwa_prepare_turn=prepare
    old_agent=cls._run_agent;signature=inspect.signature(old_agent)
    @functools.wraps(old_agent)
    async def agent(self,*args,**kwargs):
        values=signature.bind(self,*args,**kwargs);p=values.arguments
        extras=next((p.get(name,{}) for name,param in signature.parameters.items() if param.kind is inspect.Parameter.VAR_KEYWORD),{})
        def parameter(name):return p.get(name,extras.get(name))
        source=parameter('source');adapter=self._delivery_adapter_for(source)
        from contextlib import nullcontext
        scope=getattr(self,'_profile_scope_for_source',lambda source:nullcontext())
        with scope(source):
            b=bind_turn(adapter,source,parameter('session_id'),parameter('inbound_message_id') or parameter('event_message_id'),getattr(source,'message_id',None) or parameter('event_message_id'))
            if not b:return await old_agent(self,*args,**kwargs)
            token=CURRENT.set(b)
            try:
                _memory(b)
                p['context_prompt']=str(p.get('context_prompt') or '')+'\n\n'+REQUEST_GUIDANCE
                result=await old_agent(*values.args,**values.kwargs)
                stage_agent_evidence(b,result)
                return result
            finally:CURRENT.reset(token)
    cls._run_agent=agent
    old_display=cls._run_agent_display_settings
    @functools.wraps(old_display)
    def display(self,source):
        disp=old_display(self,source);b=CURRENT.get()
        if not b:return disp
        ensure_tool_registered()
        if disp.enabled_toolsets is not None:disp.enabled_toolsets=list(disp.enabled_toolsets)+['assisthub-ui']
        disp.interim_assistant_messages_enabled=False;disp._thinking_enabled=False
        disp.tool_progress_enabled=False;disp._native_slack_task_cards=True;disp.needs_progress_queue=True
        resolver=disp.resolve_display_setting
        def resolve(config,key,setting,*args,**kwargs):
            if setting in ('streaming','show_reasoning','thinking_progress','interim_assistant_messages','long_running_notifications'):return False
            return resolver(config,key,setting,*args,**kwargs)
        disp.resolve_display_setting=resolve
        surface=disp._display_surface_mode
        disp._display_surface_mode=lambda setting,*a,**k:'off' if setting in ('long_running_notifications','thinking_progress','interim_assistant_messages') else surface(setting,*a,**k)
        return disp
    cls._run_agent_display_settings=display
    old_proxy=cls._proxy_stream_consumer
    @functools.wraps(old_proxy)
    def proxy(self,*args,**kwargs):return None if CURRENT.get() else old_proxy(self,*args,**kwargs)
    cls._proxy_stream_consumer=proxy
    old_warning=cls._run_agent_inactivity_warning
    @functools.wraps(old_warning)
    async def warning(self,*args,**kwargs):
        b=CURRENT.get()
        if not b:return await old_warning(self,*args,**kwargs)
        if not _memory(b)['finished']:await progress_card(b,[],warning=True)
    cls._run_agent_inactivity_warning=warning
    old_notify=cls._run_agent_notify_long_running
    @functools.wraps(old_notify)
    async def notify(self,*args,**kwargs):
        if CURRENT.get():return
        return await old_notify(self,*args,**kwargs)
    cls._run_agent_notify_long_running=notify
    def source_is_ui(self,source):
        adapter=self._delivery_adapter_for(source)
        if not adapter or getattr(getattr(source,'platform',None),'value',None)!='feishu':return False
        sid=_current_session(adapter,source)
        return bind_turn(adapter,source,sid,'presentation',getattr(source,'message_id',None) or 'presentation') is not None
    old_reasoning=cls._hmwa_prepend_reasoning
    @functools.wraps(old_reasoning)
    def reasoning(self,result,response,source,silence):return response if source_is_ui(self,source) else old_reasoning(self,result,response,source,silence)
    cls._hmwa_prepend_reasoning=reasoning
    old_footer=cls._hmwa_runtime_footer_line
    @functools.wraps(old_footer)
    def footer(self,result,source,seconds):return None if source_is_ui(self,source) else old_footer(self,result,source,seconds)
    cls._hmwa_runtime_footer_line=footer
    cls._assisthub_ui_installed=True


# Host resolver closes over the authenticated owner/task and rechecks ACL on each
# lookup. Models receive opaque result refs only; no evidence or routing fields.
EVIDENCE_RESOLVER=ContextVar('assisthub_feishu_evidence_resolver',default=None)


def present_evidence(args,**kwargs):
    bound=CURRENT.get();resolver=EVIDENCE_RESOLVER.get()
    if bound is None or bound.turn.profile!='default' or not callable(resolver):
        return json.dumps(dict(status='unavailable'))
    from feishu_evidence_views import VIEWS,build_evidence_view,evidence_plain
    from feishu_result_cards import validate_result,should_present
    if (not isinstance(args,dict) or set(args)!={'result_ref','view'} or
        not isinstance(args['result_ref'],str) or not args['result_ref'].strip() or
        not isinstance(args['view'],str) or args['view'] not in VIEWS):
        return json.dumps(dict(status='invalid'))
    memory=_memory(bound)
    if memory['finished']:return json.dumps(dict(status='consumed'))
    try:resolved=resolver(args['result_ref'])
    except (LookupError,PermissionError):return json.dumps(dict(status='unavailable'))
    try:
        if not isinstance(resolved,dict) or set(resolved)-{'result','pack','export','detail_document_url'} or 'result' not in resolved:
            raise ValueError('invalid_host_resolution')
        resolved,payload=_stage_evidence_document(args['view'],resolved)
        view=validate_result(payload)
        uncovered='large_table_requires_document_or_attachment' if any(
            '未覆盖：large_table_requires_document_or_attachment' in row.subtitle
            for group in view.groups for row in group.rows) else None
        if not should_present(view):
            plain=evidence_plain(args['view'],**{k:v for k,v in resolved.items() if k!='detail_document_url'})
            return json.dumps(dict(status='ordinary_reply_required',plain=plain),ensure_ascii=False)
        memory['view']=view
        memory['evidence_delivery']=dict(view=args['view'],resolved=resolved,explicit=True)
        response=dict(status='staged')
        if uncovered:
            memory['uncovered']=uncovered;response['uncovered']=uncovered
        else:memory.pop('uncovered',None)
        return json.dumps(response,ensure_ascii=False)
    except ValueError:
        # No host payload, private ref or resolver exception reaches tool output.
        return json.dumps(dict(status='invalid'))


def evidence_tool_spec():
    from feishu_evidence_views import VIEWS
    def available():
        bound=CURRENT.get()
        return bound is not None and bound.turn.profile=='default'
    try:
        from tools.registry import no_cache_check_fn
    except ImportError:
        # Offline builder environment has no Hermes registry. I0 calls this in
        # Hermes, where the native decorator marks the actual per-turn check.
        pass
    else:available=no_cache_check_fn(available)
    schema=dict(name='present_evidence',description='按宿主授权结果查看证据、时间、缺口与导出背景，暂存后发送一次。',
        parameters=dict(type='object',additionalProperties=False,required=['result_ref','view'],
            properties=dict(result_ref=dict(type='string',minLength=1),view=dict(type='string',enum=list(VIEWS)))))
    return dict(name='present_evidence',toolset='assisthub-ui',schema=schema,
        handler=present_evidence,check_fn=available)


# Host-provided document/attachment publisher; never model arguments or routes.
# It receives validated evidence and returns an existing safe document URL.
EVIDENCE_DOCUMENT=ContextVar('assisthub_feishu_evidence_document',default=None)


def _stage_evidence_document(view,resolved):
    from copy import deepcopy
    from feishu_evidence_views import build_evidence_view
    resolved=deepcopy(resolved)
    payload=build_evidence_view(view,**resolved)
    uncovered=any('未覆盖：large_table_requires_document_or_attachment' in r.get('subtitle','')
        for group in payload['groups'] for r in group['rows'])
    publisher=EVIDENCE_DOCUMENT.get()
    if uncovered and not resolved.get('detail_document_url') and callable(publisher):
        try:
            url=publisher(deepcopy(resolved))
            if url:
                candidate=dict(resolved,detail_document_url=url)
                payload=build_evidence_view(view,**candidate);resolved=candidate
        except Exception:pass # A failed publisher still permits the ordinary CSV path.
    return resolved,payload


async def native_upload_evidence_csv(bound,artifact):
    """Use Hermes' existing in-process SDK upload builders and authenticated client."""
    import io
    adapter=bound.adapter
    if not getattr(adapter,'_client',None):return None
    with io.BytesIO(artifact['content']) as stream:
        body=adapter._build_file_upload_body(file_type='stream',file_name=artifact['name'],file=stream)
        request=adapter._build_file_upload_request(body)
        response=await adapter._run_blocking(adapter._client.im.v1.file.create,request)
    if not adapter._response_succeeded(response):return None
    key=adapter._extract_response_field(response,'file_key')
    return key if isinstance(key,str) and key else None


async def native_evidence_file_readback(bound,receipt):
    """Only the recorded file message in the bound conversation can confirm."""
    mid=receipt.get('message_id');key=receipt.get('file_key')
    if not mid or not key:return None
    from lark_oapi.api.im.v1 import GetMessageRequest
    request=GetMessageRequest.builder().message_id(mid).build()
    adapter=bound.adapter
    response=await adapter._run_blocking(adapter._client.im.v1.message.get,request)
    if not adapter._response_succeeded(response):return None
    for item in getattr(getattr(response,'data',None),'items',None) or ():
        try:content=json.loads(getattr(getattr(item,'body',None),'content',''))
        except (TypeError,ValueError):continue
        thread=getattr(bound.source,'thread_id',None)
        if (getattr(item,'message_id',None)==mid and getattr(item,'chat_id',None)==bound.turn.chat
            and getattr(item,'msg_type',None)=='file' and not getattr(item,'deleted',False)
            and (not thread or getattr(item,'thread_id',None)==thread)
            and isinstance(content,dict) and content.get('file_key')==key):
            return dict(status='delivered',message_id=mid)
    return None


async def deliver_evidence_file(bound,artifact):
    # Reuse the UI send fence in a separate slot; unknown never allocates a
    # second upload/message. Neither model input nor the CSV carries a recipient.
    payload=json.dumps(dict(name=artifact['name'],row_count=artifact['row_count'],
        sha256=hashlib.sha256(artifact['content']).hexdigest()),sort_keys=True)
    async def send(kind,wire,uuid,quote):
        key=await native_upload_evidence_csv(bound,artifact)
        if not key:return dict(status='unknown')
        with bound.store.transaction() as state:
            state['deliveries'][digest([NAMESPACE,asdict(bound.turn),'evidence_file'])]['file_key']=key
        return await native_send(bound,'file',json.dumps(dict(file_key=key)),uuid,True)
    return await deliver_once(bound.store,bound.turn,'evidence_csv',payload,send,
        lambda receipt:native_evidence_file_readback(bound,receipt),slot='evidence_file')


async def prepare_evidence_file(bound):
    from feishu_evidence_views import evidence_table_csv,build_evidence_view
    from feishu_result_cards import validate_result
    memory=_memory(bound);staged=memory.get('evidence_delivery')
    if not staged or staged['resolved'].get('detail_document_url'):return
    artifact=None
    try:
        artifact=evidence_table_csv(view=staged['view'],**staged['resolved'])
        if artifact is None:return
        receipt=await deliver_evidence_file(bound,artifact)
        status='delivered' if receipt.get('status')=='delivered' and receipt.get('message_id') else 'unknown'
    except Exception:
        status='unknown'
    if artifact is None:
        # An export limit/conflict leaves delivery unknown too. Count only
        # acquired rows, without inventing missing indices or claiming a file.
        pack=staged['resolved'].get('pack') or {}
        items=pack.get('items',[])
        table=items and all(item['locator'] and item['locator']['kind']=='table_cell' for item in items)
        count=len({(item['locator']['table'],item['locator']['row']) for item in items}) if table else len(items)
        if not count:return
        artifact=dict(name='evidence-full-table.csv',row_count=count)
    memory['view']=validate_result(build_evidence_view(staged['view'],**staged['resolved'],
        file_delivery=dict(name=artifact['name'],row_count=artifact['row_count'],status=status)))
    if status=='delivered':memory.pop('uncovered',None)


def stage_agent_evidence(bound, agent_result):
    """Consume current-turn tool rows before the native final ledger sends once."""
    from feishu_evidence_views import resolve_evidence_result
    from feishu_result_cards import validate_result
    memory=_memory(bound)
    if memory['finished'] or not isinstance(agent_result,dict):return False
    # A successful host-resolved choice owns this exact turn's presentation,
    # including export metadata. Transcript auto-discovery is only a fallback.
    # _memory is keyed by the complete TrustedTurn, never a prior turn/scope.
    if memory.get('evidence_delivery',{}).get('explicit'):return False
    messages=agent_result.get('messages',())
    if not isinstance(messages,(list,tuple)):return False
    for row in reversed(messages):
        if not isinstance(row,dict):continue
        if row.get('role')=='user':break
        if row.get('role')!='tool':continue
        value=row.get('content')
        try:
            if isinstance(value,str):value=json.loads(value)
            # MCP text content blocks are host tool output, never assistant prose.
            if isinstance(value,list):
                texts=[x.get('text') for x in value if isinstance(x,dict) and x.get('type')=='text']
                if len(texts)!=1:continue
                value=json.loads(texts[0])
            resolved=resolve_evidence_result(value)
            resolved,payload=_stage_evidence_document('evidence',resolved)
        except (ValueError,TypeError,KeyError):continue
        uncovered=any('未覆盖：large_table_requires_document_or_attachment' in r.get('subtitle','')
            for group in payload['groups'] for r in group['rows'])
        memory['view']=validate_result(payload)
        memory['evidence_delivery']=dict(view='evidence',resolved=resolved)
        if uncovered:memory['uncovered']='large_table_requires_document_or_attachment'
        else:memory.pop('uncovered',None)
        return True
    return False
