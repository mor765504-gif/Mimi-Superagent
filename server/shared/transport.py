"""Small JSON upstream port. No domain store, implicit credentials or fallback."""
import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class ApiError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status, self.code, self.message, self.details = status, code, message, details

    def payload(self):
        error = {'code': self.code, 'message': self.message}
        if self.details is not None:
            error['details'] = self.details
        return {'error': error}


class Transport:
    def __init__(self, upstreams=None, timeout=15):
        self.upstreams = dict(upstreams or {})
        self.timeout = timeout

    def request(self, service, path, method='GET', body=None, headers=None):
        base = self.upstreams.get(service)
        if not base:
            raise ApiError(503, 'BACKEND_UNAVAILABLE', service + ' is not configured')
        parts = urlsplit(path)
        if parts.scheme or parts.netloc or not path.startswith('/') or path.startswith('//'):
            raise ApiError(400, 'INVALID_UPSTREAM_PATH', 'Expected a relative upstream path')
        url = base.rstrip('/') + path
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, method=method,
                                         headers={'Accept': 'application/json',
                                                  **({'Content-Type': 'application/json'} if data is not None else {}),
                                                  **(headers or {})})
        # A JSON port is deliberately not the U01 streaming/chat transport.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                return None
        opener = urllib.request.build_opener(NoRedirect())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ApiError(502, 'UPSTREAM_TOO_LARGE', 'JSON upstream response exceeds limit')
                try:
                    return json.loads(raw)
                except (ValueError, UnicodeDecodeError) as error:
                    raise ApiError(502, 'INVALID_UPSTREAM_RESPONSE', 'Upstream returned invalid JSON') from error
        except urllib.error.HTTPError as error:
            raise ApiError(error.code if 400 <= error.code <= 599 else 502,
                           'UPSTREAM_ERROR', 'Upstream rejected the request', {'status': error.code}) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise ApiError(503, 'BACKEND_UNAVAILABLE', service + ' is unavailable') from error
