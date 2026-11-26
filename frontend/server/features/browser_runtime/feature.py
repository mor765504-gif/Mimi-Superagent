"""Authenticated UI bridge to an explicitly injected browser host port."""
import base64
import binascii
import struct
from copy import deepcopy
from server.shared.transport import ApiError
from server.features.groups.feature import authorize_session

_STATES={'agent','self','other'}
_STATUS={'confirmed','unknown','closed'}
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
        keys={'context':{'session_id'},'open':{'session_id'},'status':{'handle'},'frame':{'handle','generation'},'takeover':{'handle','generation'},'release':{'handle','generation'},'renew':{'handle','generation'},'disconnect':{'handle','generation'}}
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
        try: result=service.call(op,deepcopy(b),deepcopy(auth))
        except Exception as e:
            _raise_typed(e,'Browser request unavailable')
        valid=(type(result) is dict and set(result)=={'version','session_id','availability'} and result['version']=='browser-ui/1' and result['session_id']==b.get('session_id') and result['availability'] in ('available','unconfigured','paused')) if op=='context' else (type(result) is dict and set(result)=={'released'} and type(result['released']) is bool) if op=='disconnect' else frame(result) if op=='frame' else state(result)
        if valid and op not in ('context','open','disconnect'):
            st=result['state'] if op=='frame' else result
            valid=st['handle']==b['handle']
            if valid and op in ('frame','input','renew'): valid=st['generation']==b['generation']
            if valid and op in ('takeover','release') and st['status']=='confirmed': valid=st['generation']==b['generation']+1
            if valid and op=='frame': valid=st['status']=='confirmed'
        if not valid: raise ApiError(503,'BROWSER_UNKNOWN','Invalid browser service response')
        return result
    for op in ('context','open','status','frame','takeover','release','renew','input','disconnect'):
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
