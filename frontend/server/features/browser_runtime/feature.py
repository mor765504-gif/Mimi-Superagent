"""Authenticated UI bridge to an explicitly injected browser host port."""
import base64
import binascii
import inspect
import ipaddress
import json
import math
import re
import socket
import struct
import time
import urllib.parse
from copy import deepcopy
from server.shared.transport import ApiError
from server.features.groups.feature import authorize_session

_TENCENT_MAP_HOST_RE = re.compile(r'^(?:[a-z0-9-]+\.)*map\.qq\.com$')
_GOOGLE_MAPS_HOST_RE = re.compile(r'^maps\.google\.(?:[a-z]{2,3}|(?:com|co)\.[a-z]{2})$')
_GOOGLE_WWW_HOST_RE = re.compile(r'^www\.google\.(?:[a-z]{2,3}|(?:com|co)\.[a-z]{2})$')
_APPLE_MAPS_HOST_RE = re.compile(r'^maps\.apple\.com$')
_SENSITIVE_MAP_QUERY_KEYS = frozenset({
    'key', 'api_key', 'apikey', 'token', 'access_token', 'secret', 'signature', 'sig',
})
_FAKE_IP_PROXY_NET = ipaddress.ip_network('198.18.0.0/15')

_STATES={'agent','self','other'}
_STATUS={'confirmed','unknown','closed'}
_POINTER_OWNERS={'agent','human','none'}
_POINTER_MODES={'normal','performance'}
_POINTER_STATES={'idle','move','click','drag_start','drag_move','drag_end','stationary','paused','disconnected'}
_ERRORS={
    400:{'BROWSER_BAD_REQUEST','ENVIRONMENT_CAPABILITY_MISSING','ENVIRONMENT_INVALID','ENVIRONMENT_REQUIRED','DOWNLOADS_OUTSIDE_HANDOFF_DIR','WPE_OPERATION_UNSUPPORTED'},
    401:{'AUTH_REQUIRED'},
    403:{'BROWSER_DENIED','AUTH_REQUIRED'},
    404:{'HANDOFF_NOT_FOUND'},
    409:{'BROWSER_STALE','HANDOFF_REQUIRED','HANDOFF_CANCELLED','HANDOFF_STATE_CONFLICT','ENVIRONMENT_MISMATCH'},
    410:{'BROWSER_HANDLE_EXPIRED'},
    503:{'BROWSER_UNAVAILABLE','BROWSER_UNKNOWN','EGOLITE_UNAVAILABLE','VM_TRANSPORT_UNAVAILABLE','ENVIRONMENT_NOT_READY','SELKIES_WEBRTC_UNAVAILABLE','SELKIES_WEBRTC_NEGOTIATION_FAILED'},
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

_MAX_SAFE_INTEGER = 9007199254740991
_BATCH_EVENT_FIELDS = {'seq','monotonic_ms','timestamp_ms','scene_generation','window_generation','source_kind'}
_BATCH_EXTRA_FIELDS = {'monotonic_ms','dropped_move_count','events'}


def _cursor(value, minimum=0, maximum=_MAX_SAFE_INTEGER):
    return type(value) is int and minimum <= value <= maximum


def valid_pointer_batch(batch, *, handle, generation, since_seq):
    if type(batch) is not dict or batch.get('version') != 'browser-pointer-batch/1':
        return False
    latest = {k: v for k, v in batch.items() if k not in _BATCH_EXTRA_FIELDS}
    latest['version'] = 'browser-pointer/1'
    if (not valid_pointer(latest) or latest['handle'] != handle or latest['generation'] != generation
            or not _cursor(latest['event_seq'], since_seq) or not _cursor(latest['timestamp_ms'])):
        return False
    if (not _finite_num(batch.get('monotonic_ms')) or batch['monotonic_ms'] < 0
            or not _cursor(batch.get('dropped_move_count')) or type(batch.get('events')) is not list
            or len(batch['events']) > 256):
        return False
    previous_seq, previous_time = since_seq, 0
    for event in batch['events']:
        if type(event) is not dict or not _BATCH_EVENT_FIELDS.issubset(event):
            return False
        if (not _cursor(event['seq'], previous_seq + 1, latest['event_seq'])
                or not _cursor(event['timestamp_ms']) or not _cursor(event['scene_generation'])
                or not _cursor(event['window_generation']) or not _finite_num(event['monotonic_ms'])
                or not previous_time <= event['monotonic_ms'] <= batch['monotonic_ms']
                or event['source_kind'] not in ('observed_execution', 'lifecycle', 'unconfirmed_execution')):
            return False
        sample = {k: v for k, v in event.items() if k not in _BATCH_EVENT_FIELDS}
        if not valid_pointer({**latest, 'pointer': sample}):
            return False
        previous_seq, previous_time = event['seq'], event['monotonic_ms']
    return not batch['events'] or previous_seq == latest['event_seq']


def _pointer_request(body):
    if (type(body) is not dict or set(body) != {'handle', 'generation', 'since_seq'}
            or type(body['handle']) is not str or not re.fullmatch(r'[0-9a-f]{32}', body['handle'])
            or not _cursor(body['generation'], 1) or not _cursor(body['since_seq'])):
        bad()
    return body


def _pointer_query(query):
    if not {'handle','generation'} <= set(query) <= {'handle','generation','since_seq','max_events','timeout_s'}:
        bad()
    if any(type(values) is not list or len(values) != 1 or type(values[0]) is not str
           for values in query.values()):
        bad()
    values = {k: v[0] for k, v in query.items()}

    def integer(key, default=None):
        value = values.get(key)
        if value is None:
            return default
        if not re.fullmatch(r'[0-9]{1,16}', value):
            bad()
        return int(value)

    body = _pointer_request(dict(handle=values['handle'], generation=integer('generation'),
                                 since_seq=integer('since_seq', 0)))
    maximum = integer('max_events', 1024)
    timeout = values.get('timeout_s', '30')
    if not _cursor(maximum, 1, 1024) or not re.fullmatch(r'[0-9]{1,2}(?:\.[0-9]{1,3})?', timeout):
        bad()
    timeout = float(timeout)
    if not 0 < timeout <= 60:
        bad()
    return body, maximum, timeout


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

def _assert_non_private_host(hostname, port):
    if not hostname or hostname == 'localhost' or hostname.endswith('.localhost'):
        bad()
    try:
        ipaddress.ip_address(hostname)
        bad()
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        infos = []
    for info in infos:
        addr_str = info[4][0].split('%')[0]
        try:
            ip_obj = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        ip_obj = getattr(ip_obj, 'ipv4_mapped', None) or ip_obj
        # Allow 198.18.0.0/15 (macOS tun/proxy fake-IP range) for valid public domains;
        # still block loopback, link-local, RFC1918/ULA private, multicast, and unspecified targets.
        if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _FAKE_IP_PROXY_NET:
            continue
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            bad()

def _validate_navigate_url(raw_url):
    if type(raw_url) is not str or not raw_url or raw_url != raw_url.strip() or len(raw_url) > 2048 or '\0' in raw_url:
        bad()
    if any(ord(ch) < 32 or ch.isspace() for ch in raw_url):
        bad()
    try:
        parsed = urllib.parse.urlsplit(raw_url)
    except ValueError:
        bad()
    scheme = parsed.scheme.lower()
    if scheme not in ('http', 'https'):
        bad()
    if parsed.username is not None or parsed.password is not None or '@' in parsed.netloc:
        bad()
    try:
        port = parsed.port
    except ValueError:
        bad()
    if port is not None and not (1 <= port <= 65535):
        bad()
    hostname = (parsed.hostname or '').lower().rstrip('.')
    _assert_non_private_host(hostname, port or (443 if scheme == 'https' else 80))
    return raw_url

def _validate_map_preview_url(raw_url):
    if type(raw_url) is not str or not raw_url or raw_url != raw_url.strip() or len(raw_url) > 2048 or '\0' in raw_url:
        bad()
    if any(ord(ch) < 32 or ch.isspace() for ch in raw_url):
        bad()
    try:
        parsed = urllib.parse.urlsplit(raw_url)
    except ValueError:
        bad()
    if parsed.scheme.lower() != 'https':
        bad()
    if parsed.username is not None or parsed.password is not None or '@' in parsed.netloc:
        bad()
    try:
        port = parsed.port
    except ValueError:
        bad()
    if port not in (None, 443):
        bad()
    hostname = (parsed.hostname or '').lower().rstrip('.')
    path = parsed.path or '/'
    if _TENCENT_MAP_HOST_RE.fullmatch(hostname):
        provider = 'tencent_maps'
    elif _GOOGLE_MAPS_HOST_RE.fullmatch(hostname):
        provider = 'google_maps'
    elif _GOOGLE_WWW_HOST_RE.fullmatch(hostname) and (path == '/maps' or path.startswith('/maps/')):
        provider = 'google_maps'
    elif _APPLE_MAPS_HOST_RE.fullmatch(hostname):
        provider = 'apple_maps'
    else:
        bad()
    _assert_non_private_host(hostname, 443)
    clean_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _SENSITIVE_MAP_QUERY_KEYS
    ]
    clean_query = urllib.parse.urlencode(clean_pairs, doseq=True)
    sanitized_url = urllib.parse.urlunsplit(('https', hostname, path, clean_query, ''))
    return sanitized_url, provider

def _extract_png_frame(raw_payload, fallback_viewport):
    if not isinstance(raw_payload, dict):
        return None
    frame_obj = raw_payload.get('frame') if isinstance(raw_payload.get('frame'), dict) else raw_payload
    data_b64 = frame_obj.get('data_base64')
    if type(data_b64) is not str or not data_b64 or len(data_b64) > 5592408:
        return None
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (ValueError, binascii.Error):
        return None
    if not (24 <= len(raw) <= 4194304 and raw[:8] == b'\x89PNG\r\n\x1a\n' and raw[8:16] == b'\x00\x00\x00\rIHDR'):
        return None
    ihdr_w, ihdr_h = struct.unpack('>II', raw[16:24])
    vp = frame_obj.get('viewport') if isinstance(frame_obj.get('viewport'), dict) else fallback_viewport
    w = frame_obj.get('width') if type(frame_obj.get('width')) is int else vp.get('width', ihdr_w)
    h = frame_obj.get('height') if type(frame_obj.get('height')) is int else vp.get('height', ihdr_h)
    if (w, h) != (ihdr_w, ihdr_h) or not (1 <= w <= 2048 and 1 <= h <= 1536):
        return None
    return {'mime': 'image/png', 'data_base64': data_b64, 'width': w, 'height': h}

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
        keys={'context':{'session_id'},'open':{'session_id'},'status':{'handle'},'frame':{'handle','generation'},'takeover':{'handle','generation'},'release':{'handle','generation'},'renew':{'handle','generation'},'pointer':{'handle','generation'},'navigate':{'handle','generation','url'},'disconnect':{'handle','generation'}}
        if op=='input':
            kind=b.get('kind')
            if kind in ('click','move'): expected={'handle','generation','kind','x','y'}
            elif kind in ('mouse_down','mouse_up'):
                expected={'handle','generation','kind','x','y','button'} if 'button' in b else {'handle','generation','kind','x','y'}
            elif kind=='drag': expected={'handle','generation','kind','x1','y1','x2','y2'}
            elif kind=='key': expected={'handle','generation','kind','key'}
            elif kind=='type_text': expected={'handle','generation','kind','text'}
            elif kind=='scroll': expected={'handle','generation','kind','dx','dy'}
            else: bad()
        else: expected=keys[op]
        if set(b)!=expected: bad()
        if op in ('context','open'):
            if not text(b['session_id']): bad()
            if not authorize_session(app,auth,b['session_id']): raise ApiError(403,'BROWSER_DENIED','Browser access denied')
        else:
            if not text(b['handle']): bad()
            if 'generation' in b and (type(b['generation']) is not int or not 1<=b['generation']<=9007199254740991): bad()
        if op=='navigate':
            _validate_navigate_url(b['url'])
        if op=='input':
            if b['kind']=='key' and (type(b['key']) is not str or not b['key'] or len(b['key'])>128 or '\0' in b['key']): bad()
            if b['kind']=='type_text' and (type(b['text']) is not str or not b['text'] or len(b['text'])>4096 or '\0' in b['text']): bad()
            if b['kind'] in ('click','move','mouse_down','mouse_up'):
                if any(type(b[k]) not in (int,float) or not 0<=b[k]<limit for k,limit in [('x',2048),('y',1536)]): bad()
                if 'button' in b and b['button'] not in ('left','middle','right'): bad()
            if b['kind']=='drag':
                if any(type(b[k]) not in (int,float) or not 0<=b[k]<limit for k,limit in [('x1',2048),('y1',1536),('x2',2048),('y2',1536)]): bad()
            if b['kind']=='scroll' and any(type(b[k]) is not int or abs(b[k])>10000 for k in ('dx','dy')): bad()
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
            if valid and op in ('frame','input','navigate','renew'): valid=st['generation']==b['generation']
            if valid and op in ('takeover','release') and st['status']=='confirmed': valid=st['generation']==b['generation']+1
            if valid and op=='frame': valid=st['status']=='confirmed'
        if not valid: raise ApiError(503,'BROWSER_UNKNOWN','Invalid browser service response')
        return result
    for op in ('context','open','status','frame','takeover','release','renew','input','pointer','disconnect'):
        app.route('POST','/api/features/browser_runtime/'+op)(lambda request,op=op:run(request,op))

    def pointer_host(operation):
        service = app.services.get('browser_runtime')
        fn = getattr(getattr(service, 'service', service), operation, None)
        if not callable(fn):
            raise ApiError(503, 'BROWSER_UNAVAILABLE', 'Browser service unavailable')
        return fn

    def checked_batch(batch, body, cursor):
        try:
            valid = valid_pointer_batch(
                batch, handle=body['handle'], generation=body['generation'], since_seq=cursor,
            )
        except (TypeError, ValueError, OverflowError):
            valid = False
        if not valid:
            raise ApiError(503, 'BROWSER_UNKNOWN', 'Invalid browser service response')
        return batch

    def pointer_events(request):
        auth = _require_auth(request)
        if request.query:
            bad()
        body = _pointer_request(request.json)
        try:
            batch = pointer_host('get_pointer_events')(**body, identity=deepcopy(auth))
        except ApiError:
            raise
        except Exception as exc:
            _raise_typed(exc, 'Browser pointer events unavailable')
        return checked_batch(batch, body, body['since_seq'])

    def pointer_stream(request):
        from server.app import Response

        auth = _require_auth(request)
        body, maximum, timeout = _pointer_query(request.query)
        try:
            initial, subscription, read, terminal = pointer_host('subscribe_pointer')(
                **body, identity=deepcopy(auth),
            )
        except ApiError:
            raise
        except Exception as exc:
            _raise_typed(exc, 'Browser pointer stream unavailable')

        try:
            checked_batch(initial, body, body['since_seq'])
        except BaseException:
            subscription.close()
            raise

        def stream():
            cursor = body['since_seq']
            deadline = time.monotonic() + timeout
            batch = initial
            emitted = 0
            try:
                while True:
                    if batch is not None:
                        yield ('event: pointer\ndata: ' + json.dumps(batch, separators=(',', ':')) + '\n\n').encode()
                        cursor = batch['event_seq']
                        if (terminal(batch) or not batch['connected'] or batch['owner'] != 'agent'
                                or batch['pointer']['state'] in ('paused', 'disconnected')):
                            return
                        emitted += bool(batch['events'])
                        if emitted >= maximum or time.monotonic() >= deadline:
                            yield b': end\n\n'
                            return
                        # Drain immediately after a full page, before waiting for a new event.
                        if len(batch['events']) == 256:
                            batch = checked_batch(read(cursor), body, cursor)
                            if batch['events']:
                                continue
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        yield b': end\n\n'
                        return
                    if subscription.closed:
                        return
                    changed = subscription.wait(min(remaining, 1.0))
                    fresh = checked_batch(read(cursor), body, cursor)
                    batch = fresh if changed or fresh['events'] else None
                    if batch is None and time.monotonic() < deadline:
                        yield b': heartbeat\n\n'
            except Exception as exc:
                if isinstance(exc, ApiError) or getattr(exc, 'status', None) in (401, 403, 409, 410, 503):
                    return
                raise
            finally:
                subscription.close()

        return Response(stream(), 'text/event-stream; charset=utf-8')

    app.route('POST', '/api/features/browser_runtime/pointer/events')(pointer_events)
    app.route('GET', '/api/features/browser_runtime/pointer/stream')(pointer_stream)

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

    def run_map_preview(request):
        auth = _require_auth(request)
        b = request.json
        if request.query or type(b) is not dict:
            bad()
        if 'url' not in b or not set(b).issubset({'url', 'viewport', 'session_id'}):
            bad()
        session_id = b.get('session_id')
        if session_id is not None:
            if not text(session_id):
                bad()
            if not authorize_session(app, auth, session_id):
                raise ApiError(403, 'BROWSER_DENIED', 'Browser access denied')
        vp_raw = b.get('viewport')
        if vp_raw is None:
            viewport = {'width': 960, 'height': 540}
        else:
            if type(vp_raw) is not dict or set(vp_raw) != {'width', 'height'}:
                bad()
            w, h = vp_raw['width'], vp_raw['height']
            if type(w) is not int or type(h) is not int or not 1 <= w <= 2048 or not 1 <= h <= 1536:
                bad()
            viewport = {'width': w, 'height': h}

        clean_url, provider = _validate_map_preview_url(b.get('url'))
        service = app.services.get('browser_runtime')
        unavailable = {
            'ok': False,
            'error': 'browser_preview_unavailable',
            'map_url': clean_url,
            'provider': provider,
        }
        if service is None:
            return unavailable

        final_url = clean_url
        frame_obj = None

        preview_fn = getattr(service, 'map_preview', None)
        if callable(preview_fn):
            try:
                res = preview_fn(url=clean_url, viewport=dict(viewport), auth=deepcopy(auth), session_id=session_id)
            except ApiError:
                raise
            except Exception:
                return unavailable
            if isinstance(res, dict):
                cand_final = res.get('final_url') or res.get('after_url') or res.get('url')
                if cand_final:
                    final_url, _ = _validate_map_preview_url(cand_final)
                frame_obj = _extract_png_frame(res, viewport)
        elif callable(getattr(service, 'exec_browser_action', None)):
            target_sid = session_id
            if target_sid is None:
                allowed = auth.get('allowed_sessions')
                if isinstance(allowed, (list, tuple)):
                    for cand in allowed:
                        if text(cand) and authorize_session(app, auth, cand):
                            target_sid = cand
                            break
            if target_sid:
                try:
                    nav_res = service.exec_browser_action(
                        auth['principal'], auth['profile'], target_sid, 'navigate', {'url': clean_url}
                    )
                    nav_payload = nav_res[1] if isinstance(nav_res, tuple) and len(nav_res) == 2 else nav_res
                    if isinstance(nav_payload, dict):
                        cand_final = nav_payload.get('final_url') or nav_payload.get('after_url') or nav_payload.get('url')
                        if cand_final:
                            final_url, _ = _validate_map_preview_url(cand_final)
                    shot_res = service.exec_browser_action(
                        auth['principal'], auth['profile'], target_sid, 'screenshot', {}
                    )
                    shot_payload = shot_res[1] if isinstance(shot_res, tuple) and len(shot_res) == 2 else shot_res
                    if isinstance(shot_payload, dict):
                        cand_shot_final = shot_payload.get('final_url') or shot_payload.get('after_url') or shot_payload.get('url')
                        if cand_shot_final:
                            final_url, _ = _validate_map_preview_url(cand_shot_final)
                    frame_obj = _extract_png_frame(shot_payload, viewport)
                except ApiError:
                    raise
                except Exception:
                    return unavailable

        if frame_obj is None:
            return unavailable

        return {
            'ok': True,
            'provider': provider,
            'map_url': clean_url,
            'final_url': final_url,
            'data_base64': frame_obj['data_base64'],
            'width': frame_obj['width'],
            'height': frame_obj['height'],
            'frame': frame_obj,
        }

    def run_navigate(request):
        auth = _require_auth(request)
        b = request.json
        if request.query or type(b) is not dict or set(b) != {'session_id', 'url'}:
            bad()
        if not text(b.get('session_id')):
            bad()
        if not authorize_session(app, auth, b['session_id']):
            raise ApiError(403, 'BROWSER_DENIED', 'Browser access denied')
        nav_url = _validate_navigate_url(b.get('url'))
        service = app.services.get('browser_runtime')
        if service is None:
            raise ApiError(503, 'BROWSER_UNAVAILABLE', 'Browser service unavailable')
        exec_fn = getattr(service, 'exec_browser_action', None)
        nav_fn = getattr(service, 'navigate', None)
        try:
            if callable(exec_fn):
                res = exec_fn(auth['principal'], auth['profile'], b['session_id'], 'navigate', {'url': nav_url})
            elif callable(nav_fn):
                res = nav_fn(auth['principal'], auth['profile'], b['session_id'], nav_url)
            else:
                raise ApiError(503, 'BROWSER_UNAVAILABLE', 'Browser service unavailable')
        except ApiError:
            raise
        except Exception as e:
            _raise_typed(e, 'Browser navigate failed')
        payload = res[1] if isinstance(res, tuple) and len(res) == 2 else res
        after_url = None
        if isinstance(payload, dict):
            cand = payload.get('after_url') or payload.get('final_url') or payload.get('url')
            if isinstance(cand, str) and cand:
                after_url = cand
        return {
            'ok': True,
            'session_id': b['session_id'],
            'url': after_url or nav_url,
        }

    def dispatch_navigate(request):
        b = request.json
        if type(b) is dict and 'handle' in b:
            return run(request, 'navigate')
        return run_navigate(request)

    def run_stream(request, action):
        auth = _require_auth(request)
        b = request.json
        if request.query or type(b) is not dict:
            bad()
        if action == 'webrtc_status':
            if set(b) != {'handle', 'generation'}:
                bad()
        elif action == 'webrtc_offer':
            if not {'handle', 'generation', 'type', 'sdp'}.issubset(b) or not set(b).issubset({'handle', 'generation', 'type', 'sdp', 'mode'}):
                bad()
            if b.get('type') != 'offer' or type(b.get('sdp')) is not str or not b['sdp'].strip() or len(b['sdp']) > 65536 or '\0' in b['sdp']:
                bad()
            if 'mode' in b and b['mode'] is not None and b['mode'] not in _POINTER_MODES:
                bad()
        elif action == 'webrtc_ice':
            if set(b) != {'handle', 'peer_id', 'candidate'}:
                bad()
            if not text(b.get('peer_id')):
                bad()
            cand = b.get('candidate')
            if cand is not None:
                if type(cand) is not dict or not set(cand).issubset({'candidate', 'sdpMid', 'sdpMLineIndex', 'usernameFragment'}):
                    bad()
                if 'candidate' in cand and (type(cand['candidate']) is not str or len(cand['candidate']) > 2048 or '\0' in cand['candidate']):
                    bad()
        elif action == 'webrtc_mode':
            if set(b) != {'handle', 'generation', 'mode'} or b.get('mode') not in _POINTER_MODES:
                bad()
        else:  # webrtc_close
            if set(b) != {'handle', 'peer_id'} or not text(b.get('peer_id')):
                bad()
        if type(b.get('handle')) is not str or not re.fullmatch(r'[0-9a-f]{32}', b['handle']):
            bad()
        if 'generation' in b and (type(b['generation']) is not int or not 1 <= b['generation'] <= _MAX_SAFE_INTEGER):
            bad()
        service = app.services.get('browser_runtime')
        if service is None:
            raise ApiError(503, 'BROWSER_UNAVAILABLE', 'Browser service unavailable')
        try:
            payload = deepcopy(b)
            if action == 'webrtc_offer' and payload.get('mode') is None:
                payload.pop('mode', None)
            result = service.call(action, payload, deepcopy(auth))
        except ApiError:
            raise
        except Exception as e:
            _raise_typed(e, 'Browser stream request unavailable')
        if type(result) is not dict:
            raise ApiError(503, 'BROWSER_UNKNOWN', 'Invalid browser stream response')
        return result

    app.route('POST','/api/features/browser_runtime/stream/status')(lambda request:run_stream(request,'webrtc_status'))
    app.route('POST','/api/features/browser_runtime/stream/offer')(lambda request:run_stream(request,'webrtc_offer'))
    app.route('POST','/api/features/browser_runtime/stream/ice')(lambda request:run_stream(request,'webrtc_ice'))
    app.route('POST','/api/features/browser_runtime/stream/mode')(lambda request:run_stream(request,'webrtc_mode'))
    app.route('POST','/api/features/browser_runtime/stream/close')(lambda request:run_stream(request,'webrtc_close'))
    app.route('POST','/api/features/browser_runtime/handoff/request')(lambda request:run_handoff(request,'handoff_request'))
    app.route('POST','/api/features/browser_runtime/handoff/status')(lambda request:run_handoff(request,'handoff_status'))
    app.route('POST','/api/features/browser_runtime/handoff/resume')(lambda request:run_handoff(request,'handoff_resume'))
    app.route('POST','/api/features/browser_runtime/handoff/cancel')(lambda request:run_handoff(request,'handoff_cancel'))
    app.route('POST','/api/features/browser_runtime/downloads')(run_downloads)
    app.route('POST','/api/features/browser_runtime/navigate')(dispatch_navigate)
    app.route('POST','/api/features/browser_runtime/map-preview')(run_map_preview)

    # --- Unified Computer Use (noVNC Takeover) & One-Shot ProfileImporter ---

    def _get_vnc_session():
        sess = app.services.get('vnc_takeover_session')
        if sess is not None:
            return sess
        try:
            from runtime.mimi_harness.computer.cua_desktop import VncTakeoverSession
        except ImportError as exc:
            raise ApiError(503, 'BROWSER_UNAVAILABLE', 'Computer Use noVNC session unavailable') from exc
        sess = VncTakeoverSession(session_id='unified-desktop')
        app.services['vnc_takeover_session'] = sess
        return sess

    def _probe_vnc_live(vnc_sess) -> bool:
        port = getattr(vnc_sess, 'novnc_port', None)
        if not isinstance(port, int) or port <= 0:
            return False
        if bool(app.services.get('vnc_force_offline')):
            return False
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.15):
                return True
        except OSError:
            return False

    def _get_profile_importer():
        importer = app.services.get('profile_importer')
        if importer is not None:
            return importer
        try:
            from pathlib import Path
            from runtime.mimi_harness.computer.profile_importer import ProfileImporter
        except ImportError as exc:
            raise ApiError(503, 'BROWSER_UNAVAILABLE', 'ProfileImporter unavailable') from exc
        state_root = app.services.get('v18_state_root') or app.services.get('state_root')
        if not state_root:
            raise ApiError(503, 'BROWSER_UNAVAILABLE', 'State root required for ProfileImporter')
        importer = ProfileImporter(Path(state_root) / 'vm_browser_profile')
        app.services['profile_importer'] = importer
        return importer

    @app.route('GET', '/api/features/browser_runtime/vnc/status')
    def vnc_status(request):
        _require_auth(request)
        sess = _get_vnc_session()
        desc = sess.frontend_novnc_descriptor()
        desc['live'] = _probe_vnc_live(sess)
        return {'ok': True, 'vnc': sess.status(), 'descriptor': desc}

    @app.route('POST', '/api/features/browser_runtime/vnc/takeover')
    def vnc_takeover(request):
        auth = _require_auth(request)
        sess = _get_vnc_session()
        status = sess.begin_user_takeover(owner=str(auth.get('principal') or 'owner'))
        desc = sess.frontend_novnc_descriptor()
        desc['live'] = _probe_vnc_live(sess)
        return {'ok': True, 'vnc': status, 'descriptor': desc}

    @app.route('POST', '/api/features/browser_runtime/vnc/release')
    def vnc_release(request):
        auth = _require_auth(request)
        sess = _get_vnc_session()
        try:
            status = sess.release_user_takeover(owner=str(auth.get('principal') or 'owner'))
        except PermissionError as exc:
            raise ApiError(403, 'BROWSER_DENIED', str(exc)) from exc
        desc = sess.frontend_novnc_descriptor()
        desc['live'] = _probe_vnc_live(sess)
        return {'ok': True, 'vnc': status, 'descriptor': desc}

    @app.route('GET', '/api/features/browser_runtime/profile-import/status')
    def profile_import_status(request):
        _require_auth(request)
        importer = _get_profile_importer()
        needs_prompt = importer.needs_first_launch_prompt()
        meta = None
        if not needs_prompt and importer._state_marker.is_file():
            try:
                raw_meta = json.loads(importer._state_marker.read_text(encoding='utf-8'))
                if isinstance(raw_meta, dict):
                    meta = {
                        'source_browser': raw_meta.get('source_browser'),
                        'allowed_domains': list(raw_meta.get('allowed_domains') or ()),
                        'cookie_count': int(raw_meta.get('cookie_count') or 0),
                        'imported_at': raw_meta.get('imported_at'),
                        'continuous_sync': False,
                    }
            except (OSError, ValueError):
                meta = None
        return {
            'ok': True,
            'needs_first_launch_prompt': needs_prompt,
            'vm_profile_ready': not needs_prompt,
            'supported_browsers': ['chrome', 'edge', 'brave'],
            'last_import': meta,
            'notice': importer.DEVICE_BOUND_NOTICE,
        }

    @app.route('POST', '/api/features/browser_runtime/profile-import/run')
    def profile_import_run(request):
        _require_auth(request)
        import secrets as _secrets
        from runtime.mimi_harness.computer.profile_importer import BrowserStateBundle
        importer = _get_profile_importer()
        b = request.json
        if type(b) is not dict:
            bad()
        raw_domains = b.get('authorized_domains') or b.get('allowed_domains') or []
        if not isinstance(raw_domains, list) or not raw_domains:
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'authorized_domains must be a non-empty list of domains')
        clean_domains = tuple(str(d).strip().lower().lstrip('.') for d in raw_domains if isinstance(d, str) and d.strip())
        if not clean_domains:
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'authorized_domains must contain valid domain strings')
        source_browser = str(b.get('source_browser') or 'chrome').strip().lower()
        if source_browser not in ('chrome', 'edge', 'brave'):
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'source_browser must be chrome, edge, or brave')
        profile_name = str(b.get('profile_name') or 'Default').strip()[:120] or 'Default'
        raw_cookies = b.get('cookies') or []
        raw_ls = b.get('local_storage') or {}
        raw_idb = b.get('indexed_db') or {}
        if not isinstance(raw_cookies, list) or not isinstance(raw_ls, dict) or not isinstance(raw_idb, dict):
            raise ApiError(400, 'BROWSER_BAD_REQUEST', 'Invalid browser state payload')
        bundle = BrowserStateBundle(
            source_browser=source_browser,
            profile_name=profile_name,
            allowed_domains=clean_domains,
            cookies=tuple(dict(c) for c in raw_cookies if isinstance(c, dict)),
            local_storage={str(k): dict(v) for k, v in raw_ls.items() if isinstance(v, dict)},
            indexed_db=dict(raw_idb),
        )
        filtered = importer.filter_for_authorized_sites(bundle, clean_domains)
        xfer_key = _secrets.token_bytes(32)
        envelope = importer.encrypt_bundle(filtered, xfer_key)
        meta = importer.import_into_vm_context(envelope, xfer_key)
        return {
            'ok': True,
            'needs_first_launch_prompt': False,
            'vm_profile_ready': True,
            'imported_cookie_count': int(meta.get('cookie_count') or 0),
            'imported_origins': list(meta.get('allowed_domains') or ()),
            'continuous_sync': False,
            'notice': importer.DEVICE_BOUND_NOTICE,
        }
