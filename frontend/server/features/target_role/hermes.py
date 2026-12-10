"""Concrete native Hermes HTTP adapter. URLs/headers come exclusively from host."""
import json
from urllib.parse import quote, urlsplit
import urllib.request
import urllib.error
from server.shared.transport import ApiError


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _validate_header_pair(key, value):
    if not all(type(v) is str and v and '\r' not in v and '\n' not in v for v in (key, value)):
        raise ValueError('invalid_native_header')


class HermesClient:
    def __init__(self, base_url, headers=None, timeout=60):
        p = urlsplit(base_url)
        if p.scheme not in ('http','https') or not p.netloc or p.username or p.password or p.query or p.fragment:
            raise ValueError('Trusted HTTP(S) Hermes origin required')
        self.base_url, self.headers, self.timeout = base_url.rstrip('/'), dict(headers or {}), timeout
        self.opener = urllib.request.build_opener(_NoRedirect())

    def with_invocation(self, reference, audience):
        if not all(type(value) is str and value and '\r' not in value and '\n' not in value for value in (reference,audience)):
            raise ValueError('private_invocation_header_required')
        client=HermesClient(self.base_url,{**self.headers,'X-AssistHub-Invocation':reference,'X-AssistHub-Audience':audience},self.timeout)
        client.opener=self.opener
        return client

    def with_headers(self, extra_headers):
        merged = dict(self.headers)
        for key, value in dict(extra_headers or {}).items():
            _validate_header_pair(key, value)
            merged[key] = value
        client = HermesClient(self.base_url, merged, self.timeout)
        client.opener = self.opener
        return client

    def for_session(self, sid):
        return self

    def get_run(self, run_id):
        return self.open('GET', '/v1/runs/' + quote(str(run_id), safe=''))

    def stop_run(self, run_id, body=None):
        return self.open('POST', '/v1/runs/' + quote(str(run_id), safe='') + '/stop', {} if body is None else body)

    def steer_run(self, run_id, body):
        return self.open('POST', '/v1/runs/' + quote(str(run_id), safe='') + '/steer', body)

    def run_events(self, run_id):
        return self.open('GET', '/v1/runs/' + quote(str(run_id), safe='') + '/events', stream=True)

    def open(self, method, path, body=None, stream=False):
        if not path.startswith('/') or path.startswith('//') or urlsplit(path).netloc:
            raise ValueError('Native relative Hermes path required')
        data = None if body is None else json.dumps(body,ensure_ascii=False).encode()
        return self.open_wire(method, path, data, stream)

    def open_wire(self, method, path, data=None, stream=False):
        if not path.startswith('/') or path.startswith('//') or urlsplit(path).netloc:
            raise ValueError('Native relative Hermes path required')
        request = urllib.request.Request(self.base_url+path, data=data, method=method, headers={
            'Accept':'text/event-stream' if stream else 'application/json',
            **({'Content-Type':'application/json'} if data is not None else {}), **self.headers})
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            try:
                payload = json.loads(error.read(65536))
                detail = payload.get('error', {}) if isinstance(payload, dict) else {}
                if not isinstance(detail, dict) or not detail:
                    detail = payload if isinstance(payload, dict) else {}
            except (ValueError,UnicodeError): detail={}
            raise ApiError(error.code if 400 <= error.code < 600 else 502,
                detail.get('code','HERMES_REJECTED'),detail.get('message','Hermes rejected this request'),{'status':error.code}) from error
        except (OSError,urllib.error.URLError,TimeoutError) as error:
            raise ApiError(503,'HERMES_UNAVAILABLE','Hermes request outcome is unknown; read back before retry') from error
        if stream:
            if not response.headers.get('Content-Type','').startswith('text/event-stream'):
                response.close();raise ApiError(502,'HERMES_PROTOCOL','Expected native Session SSE')
            return response
        try:
            raw=response.read(8*1024*1024+1)
            if len(raw)>8*1024*1024:raise ApiError(502,'HERMES_PROTOCOL','Hermes JSON exceeds limit')
            return json.loads(raw)
        except (ValueError,UnicodeError) as error:
            raise ApiError(502,'HERMES_PROTOCOL','Invalid Hermes JSON response') from error
        finally:response.close()
