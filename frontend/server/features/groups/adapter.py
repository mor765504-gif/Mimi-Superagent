"""Thin group/session orchestration. No lab database and no chat transport."""
from urllib.parse import quote
from server.shared.transport import ApiError


def _raise(error):
    if isinstance(error, ApiError):
        raise error
    if all(hasattr(error, key) for key in ('status','code','details')):
        raise ApiError(error.status, error.code, str(error), error.details) from error
    raise error


class NativeClientTransport:
    """Reuse U01's trusted HermesClient, including its host-bound profile route."""
    def __init__(self, client):
        self.client = client

    def request(self, service, path, method='GET', body=None, headers=None):
        if service != 'hermes':
            raise ValueError('Native Hermes transport only')
        client=self.client() if callable(self.client) else self.client
        return client.open(method, path, body)


class NativeSessions:
    """The four actual fixed Hermes endpoints; no POST idempotency assumption."""
    def __init__(self, transport, history_projector=None):
        self.transport = transport
        self.history_projector = history_projector

    def request(self, method, session_id=None, body=None, suffix=''):
        path = '/api/sessions' + ('/' + quote(session_id, safe='') if session_id else '') + suffix
        return self.transport.request('hermes', path, method=method, body=body)

    def read(self, session_id):
        return self.request('GET', session_id)['session']

    def provision(self, item, request_key=None):
        # Core reservation persists the intended native ID before the first POST.
        # A retry reconciles by explicit GET; POST itself is NOT idempotent.
        sid = item['session_id']
        try:
            native = self.read(sid)
        except ApiError as error:
            if error.status != 404:
                raise
            body = {'id': sid, 'title': item['name']}
            try:
                if item.get('parent_session_id'):
                    native = self.request('POST', item['parent_session_id'], body, '/fork')['session']
                else:
                    native = self.request('POST', body=body)['session']
            except ApiError as conflict:
                if conflict.status != 409:
                    raise
                native = self.read(sid)
        if native.get('id') != sid or (item.get('parent_session_id') and native.get('parent_session_id') != item['parent_session_id']):
            raise ApiError(502, 'SESSION_BINDING_INVALID', 'Hermes returned an unexpected session')
        if native.get('title') != item['name']:
            self.rename(sid, item['name'])
        return native

    def rename(self, sid, name):
        native = self.request('PATCH', sid, {'title': name})['session']
        if native.get('id') != sid or native.get('title') != name:
            raise ApiError(502, 'SESSION_BINDING_INVALID', 'Hermes did not confirm the requested title')
        return native

    def delete(self, sid, request_key=None):
        try:
            result = self.request('DELETE', sid)
        except ApiError as error:
            if error.status == 404:
                return {'id':sid, 'deleted':True, 'already_absent':True}
            raise
        if result.get('id') != sid or result.get('deleted') is not True:
            raise ApiError(502, 'DELETE_NOT_CONFIRMED', 'Hermes did not confirm this session deletion')
        return result

    def messages(self, sid):
        result = self.request('GET', sid, suffix='/messages')
        if not isinstance(result.get('data'), list) or not result.get('session_id'):
            raise ApiError(502, 'INVALID_HISTORY', 'Hermes history response is invalid')
        # Preserve native IDs, pagination and any actual resume/rotation ID.
        return self.history_projector(result) if self.history_projector else result


class GroupsAdapter:
    def __init__(self, core, sessions, seats):
        self.core, self.sessions, self.seats = core, sessions, seats

    def call(self, op, args, identity):
        try:
            return self.core.call(op, args, identity)
        except Exception as error:
            _raise(error)

    def validate_seats(self, members, identity, *, additions=None):
        if not isinstance(members, list) or any(not isinstance(s, str) for s in members):
            raise ApiError(400, 'INVALID_MEMBERS', 'Expected seat_id array')
        checked = set(members if additions is None else additions)
        if not checked:
            return
        registry = self.seats(identity)
        if not isinstance(registry, dict) or registry.get('contract_version') != 'seats.v1':
            raise ApiError(503, 'REGISTRY_UNAVAILABLE', 'Formal seat provider required')
        active = {s['seat_id'] for s in registry['seats'] if s.get('status') == 'active'}
        if not checked.issubset(active) or not checked.issubset(identity.get('allowed_seats') or []):
            raise ApiError(403, 'SEAT_UNAVAILABLE', 'Seat is not an active authorized registry member')

    def list(self, identity):
        return {'items':self.call('list', {}, identity)}

    def create(self, args, identity, kind):
        # Do not accept browser owner/session IDs or invented Hermes fields.
        allowed = {'name','members','request_key','parent_session_id','fork_basis'}
        if not isinstance(args, dict) or set(args) - allowed:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected create fields')
        if kind == 'group':
            self.validate_seats(args.get('members', []), identity)
        item = self.call('reserve', {**args, 'kind':kind}, identity)
        if item['state'] == 'deleted':
            raise ApiError(410, 'GROUP_DELETED', 'This request created a resource that has been deleted')
        self.sessions.provision(item, request_key=args['request_key'])
        return {'item':self.call('activate', {'resource_id':item['resource_id']}, identity)}

    def update(self, rid, args, identity):
        if not isinstance(args, dict) or set(args) - {'name','members','expected_version','request_key'}:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected update fields')
        current = self.call('get', {'resource_id':rid}, identity)
        if 'members' in args:
            if not isinstance(args['members'], list) or any(not isinstance(x,str) for x in args['members']):
                raise ApiError(400, 'INVALID_MEMBERS', 'Expected seat_id array')
            self.validate_seats(args['members'], identity, additions=set(args['members']) - set(current['members']))
        item = self.call('update', {**args, 'resource_id':rid}, identity)
        if 'name' in args:
            # Reconcile native projection with Core updates. Late retries always
            # project the latest title from Core.
            try:
                item = self.core.project(rid, identity, lambda latest: self.sessions.rename(latest['session_id'], latest['name']))
            except Exception as error:
                _raise(error)
        else:
            item = self.call('get', {'resource_id':rid}, identity)
        return {'item':item}

    def delete(self, rid, args, identity):
        if not isinstance(args, dict) or set(args) - {'expected_version','request_key'}:
            raise ApiError(400, 'INVALID_INPUT', 'Unexpected delete fields')
        item = self.call('delete', {**args, 'resource_id':rid}, identity)
        native = self.sessions.delete(item['session_id'], request_key=args['request_key'])
        return {'item':item, 'session':native}

    def messages(self, rid, identity):
        item = self.call('get', {'resource_id':rid}, identity)
        if item['state'] != 'active':
            raise ApiError(410, 'GROUP_UNAVAILABLE', 'Resource is not active')
        return self.sessions.messages(item['session_id'])

    def dispatch_group(self, payload, identity, admit):
        """U01 must call this at admission, never trust a browser preflight."""
        self.validate_seats([payload.get('seat_id')], identity)
        try:
            return self.core.dispatch(payload, identity, admit)
        except Exception as error:
            _raise(error)
