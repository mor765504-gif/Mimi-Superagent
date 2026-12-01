"""Authenticated UI bridge to an explicitly injected browser host port."""
import base64
import binascii
import inspect
import math
import struct
import time
from copy import deepcopy
from server.shared.transport import ApiError
from server.features.groups.feature import authorize_session

_STATES={'agent','self','other'}
_STATUS={'confirmed','unknown','closed'}
_POINTER_OWNERS={'agent','human','none'}
_POINTER_MODES={'normal','performance'}
_POINTER_STATES={'idle','move','click','drag_start','drag_move','drag_end','stationary','paused','disconnected'}
_ERRORS={
    400:{'BROWSER_BAD_REQUEST','ENVIRONMENT_CAPABILITY_MISSING','ENVIRONMENT_INVALID','ENVIRONMENT_REQUIRED','DOWNLOADS_OUTSIDE_HANDOFF_DIR'},
    401:{'AUTH_REQUIRED'},
    403:{'BROWSER_DENIED','AUTH_REQUIRED'},
    404:{'HANDOFF_NOT_FOUND'},
    409:{'BROWSER_STALE','HANDOFF_REQUIRED','HANDOFF_CANCELLED','HANDOFF_STATE_CONFLICT','ENVIRONMENT_MISMATCH'},
    410:{'BROWSER_HANDLE_EXPIRED'},
    503:{'BROWSER_UNAVAILABLE','BROWSER_UNKNOWN','EGOLITE_UNAVAILABLE','VM_TRANSPORT_UNAVAILABLE','ENVIRONMENT_NOT_READY'},
}
def bad(): raise ApiError(400,'BROWSER_BAD_REQUEST','Invalid browser request')
def text(v,limit=256): return type(v) is str and bool(v) and v==v.strip() and len(v)<=limit and '\0' not in v
def state(v):
    if type(v) is not dict or set(v)!={'version','handle','generation','control','status','viewport'}: return False
    p=v['viewport']
    return v['version']=='browser-ui/1' and text(v['handle']) and type(v['generation']) is int and 1<=v['generation']<=9007199254740991 and type(v['control']) is str and v['control'] in _STATES and type(v['status']) is str and v['status'] in _STATUS and type(p) is dict and set(p)=={'width','height'} and type(p['width']) is int and 1<=p['width']<=2048 and type(p['height']) is int and 1<=p['height']<=1536

def frame(v):
    if type(v) is not dict or set(v)!={'state','frame'} or not state(v['state']): return False
    f=v['frame'];p=v['state']['viewport']
    if type(f) is not dict or set(f)!={'mime','data_base64','width','height'} or f['mime']!='image/png' or type(f['data_base64']) is not str or len(f['data_base64'])>5592408 or type(f['width']) is not int or type(f['height']) is not int or (f['width'],f['height'])!=(p['width'],p['height']): return False
    try: raw=base64.b64decode(f['data_base64'],validate=True)
    except (ValueError,binascii.Error): return False
    return 24<=len(raw)<=4194304 and base64.b64encode(raw).decode()==f['data_base64'] and raw[:8]==b'\x89PNG\r\n\x1a\n' and raw[8:16]==b'\x00\x00\x00\rIHDR' and struct.unpack('>II',raw[16:24])==(p['width'],p['height'])

def _finite_num(v):
    return type(v) in (int,float) and math.isfinite(v)

def valid_pointer(v):
    if type(v) is not dict or set(v)!={'version','handle','generation','scene_generation','window_generation','owner','connected','mode','viewport','guest_cursor_suppressed','event_seq','timestamp_ms','pointer'}:
        return False
    p=v['viewport']; ptr=v['pointer']
    if not (v['version']=='browser-pointer/1' and text(v['handle']) and type(v['generation']) is int and 1<=v['generation']<=9007199254740991 and type(v['scene_generation']) is int and 0<=v['scene_generation']<=9007199254740991 and type(v['window_generation']) is int and 0<=v['window_generation']<=9007199254740991 and v['owner'] in _POINTER_OWNERS and type(v['connected']) is bool and v['mode'] in _POINTER_MODES and type(v['guest_cursor_suppressed']) is bool and type(v['event_seq']) is int and v['event_seq']>=0 and type(v['timestamp_ms']) is int and v['timestamp_ms']>=0):
        return False
    if v['guest_cursor_suppressed'] and (v['owner']!='agent' or not v['connected']):
        return False
    if type(p) is not dict or set(p)!={'width','height'} or type(p['width']) is not int or not 1<=p['width']<=2048 or type(p['height']) is not int or not 1<=p['height']<=1536:
        return False
    if type(ptr) is not dict or set(ptr)!={'x','y','state','button_down','drag_origin','action_id','confirmed'}:
        return False
    if not (_finite_num(ptr['x']) and _finite_num(ptr['y']) and ptr['state'] in _POINTER_STATES and type(ptr['button_down']) is bool and type(ptr['confirmed']) is bool):
        return False
    if ptr['drag_origin'] is not None:
        if type(ptr['drag_origin']) is not dict or set(ptr['drag_origin'])!={'x','y'} or not (_finite_num(ptr['drag_origin']['x']) and _finite_num(ptr['drag_origin']['y'])):
            return False
    if ptr['action_id'] is not None and not text(ptr['action_id']):
        return False
    return True

def _build_pointer_from_service(service, b, auth):
    st=service.call('status',{'handle':b['handle']},deepcopy(auth))
    if not state(st) or st['handle']!=b['handle']:
        raise ApiError(503,'BROWSER_UNKNOWN','Invalid browser service response')
    host_svc=getattr(service,'service',service)
    snap_fn=getattr(host_svc,'get_pointer_snapshot',None)
    host_snap=None
    if callable(snap_fn):
        try:
            params=inspect.signature(snap_fn).parameters
        except (TypeError,ValueError):
            params={}
        if 'generation' in params or any(p.kind==inspect.Parameter.VAR_KEYWORD for p in params.values()):
            host_snap=snap_fn(b['handle'],generation=st['generation'],viewport=st['viewport'])
        else:
            host_snap=snap_fn(b['handle'])
    if isinstance(host_snap,dict):
        sid=host_snap.get('session_id')
        stream=host_snap.get('stream') if isinstance(host_snap.get('stream'),dict) else None
        paused=bool(host_snap.get('paused',False))
        engine_snap=host_snap.get('engine_snap') if isinstance(host_snap.get('engine_snap'),dict) else None
        stream_env=host_snap.get('stream_env') if isinstance(host_snap.get('stream_env'),dict) else None
        host_scene_gen=host_snap.get('scene_generation') if type(host_snap.get('scene_generation')) is int else None
        host_win_gen=host_snap.get('window_generation') if type(host_snap.get('window_generation')) is int else None
        streams=getattr(host_svc,'streams',None)
    else:
        sid=None
        streams=getattr(host_svc,'streams',None)
        handoffs=getattr(host_svc,'handoffs',None)
        stream=streams.get_stream(sid) if (streams is not None and sid and callable(getattr(streams,'get_stream',None))) else None
        paused=bool(handoffs.is_session_paused(sid)) if (handoffs is not None and sid and callable(getattr(handoffs,'is_session_paused',None))) else False
        engine_snap=None
        stream_env=None
        host_scene_gen=None
        host_win_gen=None

    stream_connected=bool(stream.get('connected',True)) if isinstance(stream,dict) else True
    connected=(st['status']=='confirmed') and stream_connected
    if st['status']=='closed' or not stream_connected:
        owner='none'
    elif paused or st['control']!='agent' or (isinstance(stream,dict) and stream.get('input_owner')=='human'):
        owner='human'
    elif st['status']=='unknown':
        owner='none'
    else:
        owner='agent'
    mode=stream.get('mode','normal') if isinstance(stream,dict) and stream.get('mode') in _POINTER_MODES else 'normal'

    stream_ptr=stream.get('pointer') if isinstance(stream,dict) and isinstance(stream.get('pointer'),dict) else None
    snap=engine_snap
    if stream_env is None and isinstance(stream,dict) and callable(getattr(streams,'pointer_state',None)) and sid:
        try:
            stream_env=streams.pointer_state(sid,handle=b['handle'],generation=st['generation'],viewport=st['viewport'])
        except Exception:
            stream_env=None

    if isinstance(snap,dict) and isinstance(stream_env,dict):
        use_stream=stream_env['event_seq']>snap.get('event_seq',0)
        src_snap=stream_env if use_stream else snap
    else:
        src_snap=snap if isinstance(snap,dict) else stream_env

    vp=st['viewport']
    if isinstance(src_snap,dict) and isinstance(src_snap.get('pointer'),dict):
        ptr=deepcopy(src_snap['pointer'])
        scene_gen=int(src_snap.get('scene_generation',host_scene_gen if host_scene_gen is not None else st['generation']))
        win_gen=int(src_snap.get('window_generation',host_win_gen if host_win_gen is not None else st['generation']))
        event_seq=int(src_snap.get('event_seq',0))
        ts_ms=int(src_snap.get('timestamp_ms',int(time.time()*1000)))
    elif stream_ptr is not None:
        ptr=deepcopy(stream_ptr)
        scene_gen=int(stream.get('scene_generation',host_scene_gen if host_scene_gen is not None else st['generation']))
        win_gen=int(stream.get('window_generation',host_win_gen if host_win_gen is not None else st['generation']))
        event_seq=0
        ts_ms=int(time.time()*1000)
    else:
        ptr={
            'x':vp['width']/2.0,
            'y':vp['height']/2.0,
            'state':'disconnected' if st['status']=='closed' else ('paused' if st['status']!='confirmed' else 'idle'),
            'button_down':False,
            'drag_origin':None,
            'action_id':None,
            'confirmed':False,
        }
        scene_gen=host_scene_gen if host_scene_gen is not None else st['generation']
        win_gen=host_win_gen if host_win_gen is not None else st['generation']
        event_seq=0
        ts_ms=int(time.time()*1000)

    stale_gen=st['generation']!=b['generation']
    if st['status']=='closed' or not stream_connected:
        ptr['state']='disconnected'
        ptr['button_down']=False
        ptr['drag_origin']=None
        ptr['confirmed']=False
    elif paused or st['status']!='confirmed' or stale_gen:
        ptr['state']='paused'
        ptr['button_down']=False
        ptr['drag_origin']=None
        if st['status']!='confirmed':
            ptr['confirmed']=False
    elif owner!='agent' and ptr['state'] in ('move','drag_start','drag_move','drag_end','stationary'):
        ptr['state']='paused'
        ptr['button_down']=False
        ptr['drag_origin']=None

    guest_cursor_suppressed=bool(connected and owner=='agent' and not stale_gen)
    return {
        'version':'browser-pointer/1',
        'handle':b['handle'],
        'generation':st['generation'],
        'scene_generation':scene_gen,
        'window_generation':win_gen,
        'owner':owner,
        'connected':connected,
        'mode':mode,
        'viewport':dict(vp),
        'guest_cursor_suppressed':guest_cursor_suppressed,
        'event_seq':event_seq,
        'timestamp_ms':ts_ms,
        'pointer':ptr,
    }

def _require_auth(request):
    auth=request.auth
    if not auth.get('authenticated') or not text(auth.get('principal')) or not text(auth.get('profile')):
        raise ApiError(401,'AUTH_REQUIRED','Trusted identity required')
    return auth

def _raise_typed(e, fallback_msg):
    status=getattr(e,'status',None); code=getattr(e,'code',None)
    if type(status) is int and status in _ERRORS and code in _ERRORS[status]:
        raise ApiError(status,code,fallback_msg) from None
    raise ApiError(503,'BROWSER_UNAVAILABLE','Browser service unavailable') from None

def register(app):
    def run(request,op):
        auth=_require_auth(request)
        b=request.json
        if request.query or type(b) is not dict: bad()
        keys={'context':{'session_id'},'open':{'session_id'},'status':{'handle'},'frame':{'handle','generation'},'takeover':{'handle','generation'},'release':{'handle','generation'},'renew':{'handle','generation'},'pointer':{'handle','generation'},'disconnect':{'handle','generation'}}
        if op=='input':
            if b.get('kind')=='click': expected={'handle','generation','kind','x','y'}
            elif b.get('kind')=='key': expected={'handle','generation','kind','key'}
            else: bad()
        else: expected=keys[op]
        if set(b)!=expected: bad()
        if op in ('context','open'):
            if not text(b['session_id']): bad()
            if not authorize_session(app,auth,b['session_id']): raise ApiError(403,'BROWSER_DENIED','Browser access denied')
        else:
            if not text(b['handle']): bad()
            if 'generation' in b and (type(b['generation']) is not int or not 1<=b['generation']<=9007199254740991): bad()
        if op=='input':
            if b['kind']=='key' and (type(b['key']) is not str or not b['key'] or len(b['key'])>128 or '\0' in b['key']): bad()
            if b['kind']=='click' and any(type(b[k]) not in (int,float) or not 0<=b[k]<limit for k,limit in [('x',2048),('y',1536)]): bad()
        service=app.services.get('browser_runtime')
        if service is None:
            if op=='context': return {'version':'browser-ui/1','session_id':b['session_id'],'availability':'unconfigured'}
            raise ApiError(503,'BROWSER_UNAVAILABLE','Browser service unavailable')
        try:
            if op=='pointer':
                ptr_fn=getattr(service,'pointer_state',None)
                result=ptr_fn(deepcopy(b),deepcopy(auth)) if callable(ptr_fn) else _build_pointer_from_service(service,b,auth)
            else:
                result=service.call(op,deepcopy(b),deepcopy(auth))
        except ApiError:
            raise
        except Exception as e:
            _raise_typed(e,'Browser request unavailable')
        valid=(type(result) is dict and set(result)=={'version','session_id','availability'} and result['version']=='browser-ui/1' and result['session_id']==b.get('session_id') and result['availability'] in ('available','unconfigured','paused')) if op=='context' else (type(result) is dict and set(result)=={'released'} and type(result['released']) is bool) if op=='disconnect' else valid_pointer(result) if op=='pointer' else frame(result) if op=='frame' else state(result)
        if valid and op not in ('context','open','disconnect'):
            st=result['state'] if op=='frame' else result
            valid=st['handle']==b['handle']
            if valid and op in ('frame','input','renew'): valid=st['generation']==b['generation']
            if valid and op in ('takeover','release') and st['status']=='confirmed': valid=st['generation']==b['generation']+1
            if valid and op=='frame': valid=st['status']=='confirmed'
        if not valid: raise ApiError(503,'BROWSER_UNKNOWN','Invalid browser service response')
        return result
    for op in ('context','open','status','frame','takeover','release','renew','input','pointer','disconnect'):
        app.route('POST','/api/features/browser_runtime/'+op)(lambda request,op=op:run(request,op))

    def run_handoff(request, action):
        auth=_require_auth(request)
        b=request.json
        if request.query or type(b) is not dict: bad()
        if not text(b.get('session_id')): bad()
        if not authorize_session(app,auth,b['session_id']): raise ApiError(403,'BROWSER_DENIED','Browser access denied')
        service=app.services.get('browser_runtime')
        if service is None: raise ApiError(503,'BROWSER_UNAVAILABLE','Browser service unavailable')

        if action=='handoff_status':
            if set(b)!={'session_id'}: bad()
            call_payload={'session_id':b['session_id']}
        elif action=='handoff_request':
            allowed={'session_id','reason','target_url','target_url_origin','provider_id','environment_id','initiated_by','request_key'}
            if not set(b).issubset(allowed): bad()
            reason=b.get('reason','manual')
            target_url=b.get('target_url') or b.get('target_url_origin') or 'about:blank'
            if not text(reason,32) or not text(target_url,1024): bad()
            call_payload={
                'session_id':b['session_id'],
                'reason':reason,
                'target_url':target_url,
                'initiated_by':b.get('initiated_by','user'),
            }
            if 'provider_id' in b and b['provider_id'] is not None:
                if not text(b['provider_id']): bad()
                call_payload['provider_id']=b['provider_id']
            if 'environment_id' in b and b['environment_id'] is not None:
                if not text(b['environment_id']): bad()
                call_payload['environment_id']=b['environment_id']
        else:
            if not text(b.get('handoff_id')): bad()
            if not set(b).issubset({'handoff_id','session_id','request_key','user_confirmed'}): bad()
            call_payload={'session_id':b['session_id'],'handoff_id':b['handoff_id']}
            if action=='handoff_resume':
                call_payload['user_confirmed']=bool(b.get('user_confirmed',True))
        try:
            res=service.call(action,call_payload,deepcopy(auth))
        except Exception as e:
            _raise_typed(e,'Browser handoff failed')
        return res

    def run_downloads(request):
        auth=_require_auth(request)
        b=request.json
        if request.query or type(b) is not dict: bad()
        if not text(b.get('session_id')) or not set(b).issubset({'session_id','environment_id'}): bad()
        if 'environment_id' in b and b['environment_id'] is not None and not text(b['environment_id']): bad()
        if not authorize_session(app,auth,b['session_id']): raise ApiError(403,'BROWSER_DENIED','Browser access denied')
        service=app.services.get('browser_runtime')
        if service is None: raise ApiError(503,'BROWSER_UNAVAILABLE','Browser service unavailable')
        call_payload={'session_id':b['session_id']}
        if b.get('environment_id') is not None:
            call_payload['environment_id']=b['environment_id']
        try:
            return service.call('downloads',call_payload,deepcopy(auth))
        except Exception as e:
            _raise_typed(e,'Browser downloads unavailable')

    app.route('POST','/api/features/browser_runtime/handoff/request')(lambda request:run_handoff(request,'handoff_request'))
    app.route('POST','/api/features/browser_runtime/handoff/status')(lambda request:run_handoff(request,'handoff_status'))
    app.route('POST','/api/features/browser_runtime/handoff/resume')(lambda request:run_handoff(request,'handoff_resume'))
    app.route('POST','/api/features/browser_runtime/handoff/cancel')(lambda request:run_handoff(request,'handoff_cancel'))
    app.route('POST','/api/features/browser_runtime/downloads')(run_downloads)
