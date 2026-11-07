"""Strict native routing and final-byte admission seam; no ambient authority."""
import re
import secrets
from urllib.parse import quote, unquote, urlsplit, parse_qsl
from server.features.target_role.hermes import HermesClient
from server.shared.transport import ApiError


class RoutedHermesClient(HermesClient):
    def __init__(self, host, identity, session_id=None):
        self.host, self.identity, self._session_id = host, identity, session_id
        self.session_bound_runs = session_id is not None
        self.base_url = 'core-profile-route'  # U01 lock namespace, never an origin

    def for_session(self, sid):
        self.host.call(self.identity, 'resolve', sid)
        return RoutedHermesClient(self.host, dict(self.identity), sid)

    def open_wire(self, method, path, data=None, stream=False):
        scope = self.host.scope(self.identity)
        parsed = urlsplit(path)
        if (parsed.scheme or parsed.netloc or parsed.fragment or '#' in path
                or any(ord(c) < 32 or ord(c) == 127 for c in path)
                or not path.startswith('/') or path.startswith('//')):
            raise ApiError(400, 'INVALID_NATIVE_PATH', 'Exact native relative path required')
        if path.startswith('/v1/runs'):
            match = re.fullmatch(r'/v1/runs/([A-Za-z0-9_-]{1,256})', path)
            if method != 'GET' or not match or data is not None or stream or self._session_id is None:
                raise ApiError(403, 'RUN_SESSION_REQUIRED', 'Exact session-bound run read required')
            route = self.host.call(self.identity, 'resolve', self._session_id)
            result = self.host.clients[scope][route['hermes_profile']].open_wire(method, path)
            # Readback never grants aliases. Recheck current authority AFTER I/O.
            current = self.host.call(self.identity, 'resolve', self._session_id)
            if not isinstance(result, dict) or not result.get('session_id') or not (result.get('run_id') or result.get('id')):
                raise ApiError(403, 'RUN_FORBIDDEN', 'Native run identity required')
            if any(result[k] != match[1] for k in ('id', 'run_id') if k in result):
                raise ApiError(403, 'RUN_FORBIDDEN', 'Native run identity mismatch')
            owner = self.host.call(self.identity, 'resolve', result['session_id'])
            if (owner['route_id'], owner['hermes_profile'], owner['authorization_generation']) != (current['route_id'], current['hermes_profile'], current['authorization_generation']):
                raise ApiError(403, 'RUN_FORBIDDEN', 'Run belongs to another session route')
            return result
        if method == 'GET' and path == '/api/sessions':
            rows = self.host.bindings(self.identity)['routes']
            return {'data': [{'id': r['native_sid'], 'bot_id': r['bot_id']} for r in rows if r['state'] == 'active' and r['available']]}
        match = re.fullmatch(r'/api/sessions/([^/]+)(/(?:messages|chat|chat/stream))?', parsed.path)
        if '?' in path:
            if not match or match[2] != '/messages' or method != 'GET' or not parsed.query or data is not None or stream:
                raise ApiError(400, 'INVALID_NATIVE_QUERY', 'Only message read pagination is supported')
            try:
                pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
            except ValueError:
                raise ApiError(400, 'INVALID_NATIVE_QUERY', 'Malformed pagination') from None
            if (not re.fullmatch(r'[a-z0-9=&]+', parsed.query) or len({k for k,v in pairs}) != len(pairs)
                    or any(k not in ('limit','offset','order') for k,v in pairs)):
                raise ApiError(400, 'INVALID_NATIVE_QUERY', 'Unknown or duplicate pagination parameter')
            for key, value in pairs:
                valid = value in ('oldest','latest') if key == 'order' else bool(re.fullmatch(r'0|[1-9][0-9]{0,9}', value))
                if not valid or (key != 'order' and int(value) > (500 if key == 'limit' else 2147483647)):
                    raise ApiError(400, 'INVALID_NATIVE_QUERY', 'Pagination exceeds native host bounds')
        if not match:
            raise ApiError(503, 'PROFILE_ROUTE_POLICY_UNAVAILABLE', 'Native route family needs an explicit host policy')
        sid = unquote(match[1])
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,256}', sid) or quote(sid, safe='') != match[1]:
            raise ApiError(400, 'INVALID_NATIVE_PATH', 'Malformed session path')
        route = self.host.call(self.identity, 'resolve', sid)
        if self._session_id is not None:
            bound = self.host.call(self.identity, 'resolve', self._session_id)
            if (route['route_id'], route['hermes_profile']) != (bound['route_id'], bound['hermes_profile']):
                raise ApiError(403, 'SESSION_BINDING_MISMATCH', 'Client is bound to another route')
        suffix = match[2] or ''
        if (method, suffix) not in {('GET',''), ('GET','/messages'), ('POST','/chat'), ('POST','/chat/stream')}:
            raise ApiError(503, 'PROFILE_ROUTE_POLICY_UNAVAILABLE', 'Native operation needs a host policy')
        if method == 'POST':
            transport = self.host.transport
            if not callable(transport):
                raise ApiError(503, 'NATIVE_ADMISSION_UNAVAILABLE', 'Native chat admission transport is not configured')
            envelope = self.host.call(self.identity, 'issue_turn', self.host.ports[scope],
                'host-turn-' + secrets.token_hex(24), sid, method, path, data)
            # C3 callable must validate/admit at the native boundary and bind its
            # descriptor inside the executor. It returns HermesClient.open's
            # JSON result or an SSE response (readline/close). No raw fallback.
            return transport(profile=route['hermes_profile'], method=method, path=path,
                             body=data, stream=stream, envelope=envelope)
        return self.host.clients[scope][route['hermes_profile']].open_wire(method, path, data, stream)
