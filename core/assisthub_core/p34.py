"""Default service-key authenticated IPC, composed on the existing Core Store.

The worker socket remains trusted IPC. The default scope additionally requires
proof of its private host key; scope text, generic ingest and RPC ids grant nothing.
Same-UID code/key access remains inside the host trust boundary.
"""
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import stat
import time
from .research.repository import transaction, commit_fence

TOOLS=frozenset(('research_public','inspect_github','get_research_result','find_ebooks',
                 'get_ebook_request','acquire_ebook','deliver_ebook'))
RESOURCE_OPS={
    'find_ebooks':frozenset(('start_ebook_request','record_candidates','read_ebook_request','cancel_request')),
    'get_ebook_request':frozenset(('read_ebook_request',)),
    'acquire_ebook':frozenset(('prepare_acquisition','adopt_artifact','read_artifact','read_ebook_request','cancel_request')),
    'deliver_ebook':frozenset(('claim_delivery','artifact_content','read_artifact','check_delivery',
                            'record_delivery','read_delivery','delivery_readback_target')),
}
RECOVERY=frozenset(('read_research_result','record_usage_refs','attempt_active','cancel_research_request',
                   'read_ebook_request','read_artifact','read_delivery','record_delivery',
                   'delivery_readback_target','cancel_request'))


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()


def digest(value):return hashlib.sha256(canonical(value)).hexdigest()


def operation_key(event,tool,arguments_hash):
    # Only GitHub inspection admits multiple parameter-bound reads per turn.
    return digest([event,tool,arguments_hash] if tool=='inspect_github' else [event,tool])


def mac(key,value):return hmac.new(key,b'AssistHub-P34-service-v1\0'+canonical(value),hashlib.sha256).hexdigest()


def load_service_key(path):
    path=Path(path)
    if not path.is_absolute():raise ValueError('private_p34_key_required')
    for parent in path.parents:
        if parent.is_symlink() or parent.stat().st_mode & 0o022 and parent not in (Path('/tmp'),Path('/private/tmp')):
            raise ValueError('private_p34_key_required')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o137 or info.st_uid not in (0,os.geteuid()):
            raise ValueError('private_p34_key_required')
        key=stream.read(4097)
    if not 32<=len(key)<=4096:raise ValueError('private_p34_key_required')
    return key


class SignedP34Client:
    def __init__(self,core,key,clock=time.time):self.core,self.key,self.clock=core,key,clock
    def call(self,operation,args=None):
        body={'scope':'default','operation':operation,'args':{} if args is None else args,'issued':self.clock()}
        return self.core.call('p34',dict(body,signature=mac(self.key,body)))
    def identity(self,scope):
        if scope!='default':raise ValueError('default_mapping_required')
        value=self.call('identity')
        if not isinstance(value,dict) or value.get('scope')!=scope:raise ValueError('core_scope_mapping_mismatch')
        return {k:value[k] for k in ('owner','profile','chat')}
    def business(self,domain,operation,args,request_key):
        return self.call('business',{'domain':domain,'operation':operation,'args':args,'request_key':request_key})


class P34Service:
    def __init__(self,host,key,clock=time.time):
        if not isinstance(key,bytes) or not 32<=len(key)<=4096:raise ValueError('private_p34_key_required')
        self.host,self.store,self.key,self.clock=host,host.store,key,clock

    def _identity(self):
        value=self.host.scopes.get('default')
        if not isinstance(value,dict) or set(value)!={'owner','profile','chat'} or value.get('profile')!='default' or not all(isinstance(v,str) and v for v in value.values()):
            raise ValueError('default_identity_unconfigured')
        return dict(value)

    def _turn(self,conn,event):
        row=conn.execute('SELECT * FROM p34_turns WHERE event_key=?',(event,)).fetchone()
        identity=self._identity()
        if row is None or any(row[k]!=v for k,v in identity.items()):raise ValueError('p34_turn_unavailable')
        return row

    def call(self,request):
        from .service_host import ServiceRejected
        try:
            if not isinstance(request,dict) or set(request)!={'scope','operation','args','issued','signature'}:
                raise ValueError('p34_authentication_required')
            body={k:v for k,v in request.items() if k!='signature'}
            if (body['scope']!='default' or not isinstance(body['args'],dict) or
                    type(body['issued']) not in (int,float) or not math.isfinite(body['issued']) or
                    not -5<=self.clock()-body['issued']<=300 or not isinstance(request['signature'],str) or
                    not hmac.compare_digest(request['signature'],mac(self.key,body))):
                raise ValueError('p34_authentication_required')
            identity=self._identity();op=body['operation'];a=body['args']
            if op=='identity':
                if a:raise ValueError('invalid_p34_arguments')
                return dict(identity,scope='default')
            if op=='business':return self._business(a)
            with transaction(self.store) as conn:
                if op=='register_turn':
                    if set(a)!={'identity','message_id','input_hash'} or a['identity']!=dict(identity,scope='default') or not isinstance(a['message_id'],str) or not 0<len(a['message_id'])<=512 or not _hash(a['input_hash']):
                        raise ValueError('invalid_p34_turn')
                    event=digest([a['identity'],a['message_id']])
                    old=conn.execute('SELECT * FROM p34_turns WHERE event_key=?',(event,)).fetchone()
                    if old is not None:
                        self._turn(conn,event)
                        if old['input_hash']!=a['input_hash']:raise ValueError('turn_payload_conflict')
                    else:conn.execute('INSERT INTO p34_turns(event_key,owner,profile,chat,message_id,input_hash) VALUES(?,?,?,?,?,?)',
                            (event,identity['owner'],identity['profile'],identity['chat'],a['message_id'],a['input_hash']))
                    return {'event_key':event,'created':old is None}
                if op in ('read_turn','cancel_turn'):
                    if set(a)!={'event_key'}:raise ValueError('invalid_p34_arguments')
                    row=self._turn(conn,a['event_key'])
                    if op=='cancel_turn':conn.execute('UPDATE p34_turns SET cancelled=1 WHERE event_key=?',(a['event_key'],))
                    return {'event_key':row['event_key'],'cancelled':bool(row['cancelled']) or op=='cancel_turn'}
                if op=='authorize':
                    if set(a)!={'event_key','tool','arguments_hash'} or a['tool'] not in TOOLS or not _hash(a['arguments_hash']):
                        raise ValueError('invalid_p34_arguments')
                    row=self._turn(conn,a['event_key'])
                    if row['cancelled']:raise ValueError('turn_cancelled')
                    key=operation_key(a['event_key'],a['tool'],a['arguments_hash'])
                    stored_tool=a['tool']
                    if a['tool']=='inspect_github':
                        # Preserve pre-upgrade grants/results and their original
                        # single-payload contract; never mint a replacement key.
                        legacy=digest([a['event_key'],a['tool']])
                        if conn.execute('SELECT 1 FROM p34_operations WHERE operation_key=?',(legacy,)).fetchone():key=legacy
                        else:
                            # v16 already has UNIQUE(event_key,tool). Qualify only
                            # this read's internal slot without a schema change.
                            stored_tool='inspect_github:'+a['arguments_hash']
                    old=conn.execute('SELECT * FROM p34_operations WHERE operation_key=?',(key,)).fetchone()
                    if old is not None and old['arguments_hash']!=a['arguments_hash']:raise ValueError('message_operation_payload_conflict')
                    if old is None:conn.execute('INSERT INTO p34_operations VALUES(?,?,?,?)',(key,a['event_key'],stored_tool,a['arguments_hash']))
                    return {'request_key':key,'created':old is None}
                raise ValueError('unknown_p34_operation')
        except (ValueError,TypeError,KeyError,OverflowError) as exc:
            raise ServiceRejected(str(exc) if isinstance(exc,ValueError) else 'invalid_p34_request') from None

    def _business(self,a):
        if set(a)!={'domain','operation','args','request_key'} or not isinstance(a['args'],dict):raise ValueError('invalid_p34_arguments')
        domain,op,args=a['domain'],a['operation'],a['args']
        with self.store._lock:
            row=self.store.conn.execute('SELECT * FROM p34_operations WHERE operation_key=?',(a['request_key'],)).fetchone()
            if row is None:raise ValueError('trusted_ingress_required')
            turn=self._turn(self.store.conn,row['event_key']);tool=row['tool']
            if tool.startswith('inspect_github:'):
                if (not _hash(row['arguments_hash']) or tool!='inspect_github:'+row['arguments_hash']
                    or row['operation_key']!=operation_key(row['event_key'],'inspect_github',row['arguments_hash'])):
                    raise ValueError('p34_operation_binding_mismatch')
                tool='inspect_github'
            if turn['cancelled'] and op not in RECOVERY:raise ValueError('turn_cancelled')
        if domain=='research':
            if tool=='get_research_result':
                if op!='read_research_result':raise ValueError('p34_operation_forbidden')
            elif tool not in ('research_public','inspect_github'):raise ValueError('p34_operation_forbidden')
            if op=='create_research_request' and (args.get('operation')!=tool or args.get('request_key')!=a['request_key']):
                raise ValueError('p34_operation_binding_mismatch')
        elif domain=='resources':
            if op not in RESOURCE_OPS.get(tool,()):raise ValueError('p34_operation_forbidden')
            if 'request_key' in args and args['request_key']!=a['request_key']:raise ValueError('p34_operation_binding_mismatch')
        else:raise ValueError('p34_operation_forbidden')
        def check(conn):
            current=self._turn(conn,row['event_key'])
            if current['cancelled'] and op not in RECOVERY:raise ValueError('turn_cancelled')
        with commit_fence(self.store,check):
            return self.host.call(domain,{'scope':'default','operation':op,'args':args},p34_authenticated=True)


def _hash(value):return isinstance(value,str) and len(value)==64 and all(c in '0123456789abcdef' for c in value)
