"""C2 final-byte HTTP callable. Headers are private and request local."""
import base64
import json
import re
import urllib.request
import urllib.error
from urllib.parse import quote, urlsplit

HEADER = 'X-AssistHub-Native-Turn'
HEADER_LIMIT = 8192


def encode_envelope(envelope):
    raw = json.dumps(envelope, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()
    encoded = base64.urlsafe_b64encode(raw).decode('ascii')
    if len(encoded) > HEADER_LIMIT:
        raise ValueError('native_envelope_limit')
    return encoded


def decode_envelope(value):
    if not isinstance(value, str) or len(value) > HEADER_LIMIT:
        raise ValueError('native_envelope_limit')
    decoded = json.loads(base64.b64decode(value, altchars=b'-_', validate=True))
    if encode_envelope(decoded) != value:
        raise ValueError('noncanonical_native_envelope')
    return decoded


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class NativeTransportError(RuntimeError):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


class ProfileTransport:
    def __init__(self, clients):
        self.clients = dict(clients)
        self.opener = urllib.request.build_opener(_NoRedirect())

    def with_invocation(self, reference, audience):
        def bind(value):
            if isinstance(value, dict):
                return {key: bind(client) for key, client in value.items()}
            return value.with_invocation(reference, audience)
        result = ProfileTransport(bind(self.clients))
        result.opener = self.opener
        return result

    def __call__(self, *, profile, method, path, body, stream, envelope):
        if (method != 'POST' or not isinstance(body, bytes) or
                not re.fullmatch(r'/api/sessions/[A-Za-z0-9_-]{1,256}/chat(?:/stream)?', path) or
                type(stream) is not bool or path.endswith('/stream') != stream):
            raise ValueError('exact_native_wire_request_required')
        if profile in self.clients:
            client = self.clients[profile]
        else:
            claims = envelope['claims']
            client = self.clients[(claims['principal'], claims['core_profile'])][profile]
        headers = dict(client.headers)
        if any(k.lower() in {HEADER.lower(), 'x-hermes-session-key'} for k in headers):
            raise ValueError('reserved_native_header')
        if not any(k.lower() == 'authorization' and v.startswith('Bearer ') for k, v in headers.items()):
            raise ValueError('configured_native_bearer_required')
        headers.update({HEADER: encode_envelope(envelope), 'Content-Type': 'application/json',
                        'Accept': 'text/event-stream' if stream else 'application/json'})
        # The signed path remains unprefixed. The native router authenticates the prefix.
        prefix = '/p/' + quote(profile, safe='')
        origin = urlsplit(client.base_url)
        if (origin.scheme not in ('http', 'https') or not origin.netloc or origin.username or origin.password
                or origin.query or origin.fragment or origin.path not in ('', prefix)):
            raise ValueError('configured_native_origin_or_profile_prefix_required')
        target = client.base_url + ('' if origin.path == prefix else prefix) + path
        request = urllib.request.Request(target,
                                         data=body, method=method, headers=headers)
        try:
            response = self.opener.open(request, timeout=client.timeout)
        except urllib.error.HTTPError as exc:
            status = exc.code if 400 <= exc.code < 600 else 502
            exc.close()
            raise NativeTransportError(status, 'NATIVE_REQUEST_REJECTED') from None
        except (OSError, urllib.error.URLError, TimeoutError):
            raise NativeTransportError(503, 'NATIVE_OUTCOME_UNKNOWN') from None
        if stream:
            if not response.headers.get('Content-Type', '').startswith('text/event-stream'):
                response.close()
                raise ValueError('native_sse_required')
            return response
        try:
            raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise ValueError('native_response_limit')
            return json.loads(raw)
        finally:
            response.close()
