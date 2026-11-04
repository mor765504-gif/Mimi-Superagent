"""Read-only enterprise context from an explicitly configured trusted host service.

The host authenticates and fences the session and performs current policy checks.
This adapter neither authenticates users nor creates an authority store.
"""
from copy import deepcopy
import threading
import time
import uuid

from server.shared.transport import ApiError

BASE = '/api/features/enterprise_access/context'
_STATES = frozenset(('available', 'unconfigured', 'paused', 'retired', 'failed'))
_CAPABILITIES = frozenset(('finance', 'meetings', 'browser'))
_OPERATIONS = frozenset(('list_materials', 'get_revision', 'revise', 'revise_cell', 'answer', 'export',
                         'load_transcript', 'save_transcript', 'get_minutes', 'confirm_action',
                         'receipt', 'receipt_by_key', 'original_open', 'original_read', 'original_release',
                         'revision_status', 'revision_resume', 'import_prepare', 'import_approve_read', 'import_approve_processing', 'import_commit', 'import_status'))


class HostAccess:
    """Use the host's existing authenticated selector bridge to the Core operation."""
    def __init__(self, host_call, selector_for_auth, *, watch_factory=None, poll_wait=15, idle_timeout=30, max_lifetime=300):
        if watch_factory is not None and not callable(watch_factory): raise ValueError('invalid watch factory')
        if not 0 < poll_wait <= 20 or not poll_wait < idle_timeout <= 30 or not 0 < max_lifetime <= 300: raise ValueError('invalid watch limits')
        self.host_call = host_call
        self.selector_for_auth = selector_for_auth
        self.watch_factory, self.poll_wait = watch_factory, poll_wait
        self.idle_timeout, self.max_lifetime = idle_timeout, max_lifetime
        self._watch_lock = threading.Lock()
        self._watches = {}
        self._closed = False

    def read_context(self, auth):
        selector = self.selector_for_auth(auth)
        if not _text(selector):
            raise ApiError(503, 'ACCESS_SESSION_UNAVAILABLE', 'Trusted session binding unavailable')
        return self.host_call('enterprise_access', {
            'selector': selector, 'operation': 'read_context', 'args': {}})


    def _renew(self, watch_id, row):
        with row['condition']:
            if row['closed']: return
            old = row.get('timer')
            if old is not None: old.cancel()
            row['lease_version'] = row.get('lease_version', 0) + 1
            version = row['lease_version']
            delay = min(self.idle_timeout, max(0, row['deadline'] - time.monotonic()))
            def expire():
                with row['condition']:
                    if row['closed'] or row['lease_version'] != version: return
                    row['closed'] = True; row['condition'].notify_all()
                self._drop(watch_id)
            timer = threading.Timer(delay, expire); timer.daemon = True
            row['timer'] = timer; timer.start()

    def _drop(self, watch_id):
        with self._watch_lock:
            row = self._watches.pop(watch_id, None)
        if row is not None:
            with row['condition']:
                row['closed'] = True
                row['condition'].notify_all()
            timer = row.get('timer')
            if timer is not None: timer.cancel()
            port = row.get('port')
            if port is not None:
                try: port.close()
                except Exception: pass

    def close(self):
        with self._watch_lock:
            self._closed = True
            ids = list(self._watches)
        for watch_id in ids: self._drop(watch_id)

    def _identity(self, auth):
        if not auth.get('authenticated') or not _text(auth.get('principal')) or not _text(auth.get('profile')):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        selector = self.selector_for_auth(auth)
        if not _text(selector): raise ApiError(503, 'WATCH_UNAVAILABLE', 'Trusted session binding unavailable')
        return (auth['principal'], auth['profile'], selector)

    def open_watch(self, auth):
        if self.watch_factory is None: raise ApiError(503, 'WATCH_UNAVAILABLE', 'Trusted watch is not configured')
        identity = self._identity(auth)
        row = dict(condition=threading.Condition(), identity=identity, snapshot=None, terminal=None, error=False, closed=False, port=None, deadline=time.monotonic()+self.max_lifetime)
        watch_id = uuid.uuid4().hex
        with self._watch_lock:
            if self._closed or len(self._watches) >= 128: raise ApiError(503, 'WATCH_UNAVAILABLE', 'Watch capacity unavailable')
            self._watches[watch_id] = row
        def reader():
            try:
                port = self.watch_factory(identity[2])
                with row['condition']:
                    if row['closed']:
                        port.close(); return
                    row['port'] = port
                first = port.next_frame()
                if (type(first) is not dict or set(first) != {'version','type','stream_epoch','sequence','context'} or
                    first['version'] != 'enterprise-watch/1' or first['type'] != 'snapshot' or
                    type(first['sequence']) is not int or first['sequence'] != 0 or
                    not _text(first['stream_epoch']) or len(first['stream_epoch']) > 128): raise ValueError('invalid snapshot')
                context = _project(first['context'], auth)
                if 'generation' not in context: raise ValueError('generation required')
                snapshot = dict(first, context=context)
                with row['condition']:
                    row['snapshot'] = snapshot; row['condition'].notify_all()
                frame = port.next_frame()
                reasons = {'binding_changed','authority_changed','revoked','expired','source_eof','stopped','server_closing','overflow'}
                if (type(frame) is not dict or set(frame) != {'version','type','stream_epoch','sequence','reason'} or
                    frame['version'] != 'enterprise-watch/1' or frame['type'] != 'invalidate' or
                    frame['stream_epoch'] != first['stream_epoch'] or type(frame['sequence']) is not int or
                    frame['sequence'] != 1 or frame['reason'] not in reasons): raise ValueError('invalid invalidation')
                with row['condition']:
                    row['terminal'] = frame; row['condition'].notify_all()
            except Exception:
                with row['condition']:
                    row['error'] = True; row['condition'].notify_all()
            finally:
                port = row.get('port')
                if port is not None:
                    try: port.close()
                    except Exception: pass
        self._renew(watch_id, row)
        threading.Thread(target=reader, daemon=True).start()
        with row['condition']:
            row['condition'].wait_for(lambda: row['snapshot'] is not None or row['error'] or row['closed'], timeout=5)
            snapshot = row['snapshot']
            failed = row['error'] or row['closed'] or snapshot is None or row['terminal'] is not None
        if not failed:
            try:
                current = _project(self.read_context(auth), auth)
                failed = any(snapshot['context'].get(k) != current.get(k) for k in ('customer_id','principal_id','session_id','generation')) or current.get('generation') is None or self._identity(auth) != identity
                with row['condition']: failed = failed or row['error'] or row['closed'] or row['terminal'] is not None
            except Exception: failed = True
        if failed:
            self._drop(watch_id); raise ApiError(503, 'WATCH_UNAVAILABLE', 'Trusted watch unavailable')
        return dict(watch_id=watch_id, **snapshot)

    def poll_watch(self, auth, watch_id, epoch, sequence):
        if not _text(watch_id) or len(watch_id) != 32 or any(c not in '0123456789abcdef' for c in watch_id) or not _text(epoch) or len(epoch)>128 or type(sequence) is not int or sequence != 0:
            raise ApiError(400, 'INVALID_WATCH_REQUEST', 'Invalid watch request')
        with self._watch_lock: row = self._watches.get(watch_id)
        if row is None: raise ApiError(503, 'WATCH_UNAVAILABLE', 'Watch is unavailable')
        try: identity = self._identity(auth)
        except Exception:
            self._drop(watch_id); raise
        if identity[:2] != row['identity'][:2]:
            self._drop(watch_id); raise ApiError(403, 'WATCH_DENIED', 'Watch scope changed')
        self._renew(watch_id, row)
        with row['condition']:
            bad = row['snapshot'] is None or epoch != row['snapshot']['stream_epoch'] or row.get('polling', False)
            if not bad:
                row['polling'] = True
                try:
                    row['condition'].wait_for(lambda: row['terminal'] is not None or row['error'] or row['closed'], timeout=self.poll_wait)
                    terminal, failed = row['terminal'], row['error'] or row['closed']
                    if terminal is not None and not failed: row['closed'] = True
                finally: row['polling'] = False
        if bad:
            self._drop(watch_id); raise ApiError(400, 'INVALID_WATCH_REQUEST', 'Watch epoch or concurrent poll invalid')
        if failed:
            self._drop(watch_id); raise ApiError(503, 'WATCH_UNAVAILABLE', 'Watch ended')
        try: latest = self._identity(auth)
        except Exception:
            self._drop(watch_id); raise
        if latest[:2] != row['identity'][:2]:
            self._drop(watch_id); raise ApiError(403, 'WATCH_DENIED', 'Watch scope changed')
        # Selector resolution may race a just-committed invalidation. Wait only
        # for the old identity-free terminal; never turn a heartbeat into proof.
        if terminal is None and (latest != row['identity'] or identity != row['identity']):
            with row['condition']:
                row['condition'].wait_for(lambda: row['terminal'] is not None or row['error'] or row['closed'], timeout=2)
                terminal = row['terminal'] if not row['error'] and not row['closed'] else None
                if terminal is not None: row['closed'] = True
        if terminal is not None:
            self._drop(watch_id); return terminal
        if latest != row['identity'] or identity != row['identity']:
            self._drop(watch_id); raise ApiError(403, 'WATCH_DENIED', 'Watch scope changed')
        return dict(version='enterprise-watch/1', type='pending', stream_epoch=epoch, sequence=0)

    def close_watch(self, auth, watch_id, epoch, sequence):
        if not _text(watch_id) or len(watch_id)!=32 or any(c not in '0123456789abcdef' for c in watch_id) or not _text(epoch) or type(sequence) is not int or sequence != 0:
            raise ApiError(400, 'INVALID_WATCH_REQUEST', 'Invalid watch request')
        with self._watch_lock: row = self._watches.get(watch_id)
        if row is None: return {'closed':True}
        if self._identity(auth) != row['identity'] or not row['snapshot'] or row['snapshot']['stream_epoch'] != epoch:
            raise ApiError(403, 'WATCH_DENIED', 'Watch scope changed')
        self._drop(watch_id); return {'closed':True}


def _text(value):
    return type(value) is str and bool(value) and value == value.strip()


def _project(result, auth):
    if not isinstance(result, dict) or result.get('version') != 'enterprise-context/1':
        raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid enterprise context')
    identities = ('session_id', 'customer_id', 'principal_id')
    caps = result.get('capabilities')
    if (not all(_text(result.get(key)) for key in identities)
            or result['principal_id'] != auth['principal']
            or not isinstance(caps, dict) or set(caps) != _CAPABILITIES
            or not all(type(value) is str and value in _STATES for value in caps.values())):
        raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid enterprise context')
    projected = {'version': 'enterprise-context/1',
            **{key: result[key] for key in identities},
            'capabilities': {key: caps[key] for key in ('finance', 'meetings', 'browser')}}
    if 'generation' in result:
        generation = result['generation']
        if type(generation) is not int or generation < 1 or generation > 9007199254740991:
            raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid enterprise generation')
        projected['generation'] = generation
    if 'operations' in result:
        operations = result['operations']
        if (not isinstance(operations, dict) or not set(operations) <= _OPERATIONS
                or not all(type(state) is str and state in _STATES for state in operations.values())):
            raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid enterprise context')
        projected['operations'] = dict(operations)
    if 'permissions' in result:
        permissions = result['permissions']
        if type(permissions) is not dict:
            raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid permissions')
        projected['permissions'] = {}
        if 'finance' in permissions:
            finance = permissions['finance']
            if type(finance) is not dict or any(type(k) is not str or not k or type(v) is not bool for k,v in finance.items()):
                raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid finance permissions')
            projected['permissions']['finance'] = dict(finance)
        if 'meetings' in permissions:
            meetings = permissions['meetings']
            allowed = {'load_transcript','save_transcript','get_minutes','confirm_action','receipt','receipt_by_key','asr_archive_commit'}
            if type(meetings) is not dict or not set(meetings) <= allowed or any(type(k) is not str or type(v) is not bool for k,v in meetings.items()):
                raise ApiError(502, 'INVALID_ACCESS_RESPONSE', 'Invalid meeting permissions')
            projected['permissions']['meetings'] = dict(meetings)
    # Other metadata has no frozen safe schema; do not forward nested secrets.
    return projected


def register(app):
    def watch_auth(request):
        auth=request.auth
        if not auth.get('authenticated') or not _text(auth.get('principal')) or not _text(auth.get('profile')):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        if request.query or type(request.json) is not dict: raise ApiError(400, 'INVALID_WATCH_REQUEST', 'Invalid watch request')
        service=app.services.get('enterprise_access')
        if not isinstance(service, HostAccess): raise ApiError(503, 'WATCH_UNAVAILABLE', 'Trusted watch unavailable')
        return service, auth

    @app.route('POST', '/api/features/enterprise_access/watch/open')
    def watch_open(request):
        service,auth=watch_auth(request)
        if request.json != {}: raise ApiError(400, 'INVALID_WATCH_REQUEST', 'Invalid watch request')
        return service.open_watch(auth)

    @app.route('POST', '/api/features/enterprise_access/watch/poll')
    def watch_poll(request):
        service,auth=watch_auth(request); body=request.json
        if set(body) != {'watch_id','stream_epoch','sequence'}: raise ApiError(400, 'INVALID_WATCH_REQUEST', 'Invalid watch request')
        return service.poll_watch(auth,body['watch_id'],body['stream_epoch'],body['sequence'])

    @app.route('POST', '/api/features/enterprise_access/watch/close')
    def watch_close(request):
        service,auth=watch_auth(request); body=request.json
        if set(body) != {'watch_id','stream_epoch','sequence'}: raise ApiError(400, 'INVALID_WATCH_REQUEST', 'Invalid watch request')
        return service.close_watch(auth,body['watch_id'],body['stream_epoch'],body['sequence'])

    @app.route('GET', BASE)
    def context(request):
        auth = request.auth
        if not auth.get('authenticated') or not _text(auth.get('principal')) or not _text(auth.get('profile')):
            raise ApiError(401, 'AUTH_REQUIRED', 'Trusted host identity is required')
        if request.query or request.json is not None or request.body:
            raise ApiError(400, 'INVALID_ACCESS_REQUEST', 'Context request takes no parameters')
        service = app.services.get('enterprise_access')
        read = getattr(service, 'read_context', None)
        if not callable(read):
            read = getattr(service, 'call', None)
        if not callable(read) and callable(service):
            read = service
        if not callable(read):
            raise ApiError(503, 'ACCESS_UNAVAILABLE', 'Enterprise context service is not configured')
        try:
            result = read(deepcopy(auth))
        except ApiError as error:
            if error.status == 403:
                raise ApiError(403, 'ACCESS_DENIED', 'Enterprise context access denied') from None
            raise ApiError(503, 'ACCESS_UNAVAILABLE', 'Enterprise context service is unavailable') from None
        except PermissionError:
            raise ApiError(403, 'ACCESS_DENIED', 'Enterprise context access denied') from None
        except Exception as error:
            if (getattr(error, 'code', None) == 'SERVICE_REJECTED'
                    or error.__class__.__name__ == 'ServiceRejected'):
                raise ApiError(403, 'ACCESS_DENIED', 'Enterprise context access denied') from None
            raise ApiError(503, 'ACCESS_UNAVAILABLE', 'Enterprise context service is unavailable') from None
        projected = _project(result, auth)
        if isinstance(service, HostAccess) and service.watch_factory is not None:
            projected['watch_available'] = True
        return projected
