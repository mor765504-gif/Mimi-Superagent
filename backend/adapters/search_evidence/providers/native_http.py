"""Fixed native metadata endpoints over the existing bounded stdlib public GET.

Construction is passive. Injecting DNS/wire seams is trusted host/test code only;
no endpoint, private-network bypass, credential, proxy or redirect flag exists.
"""
import asyncio
from collections.abc import Mapping
import http.client
import json
import subprocess
import sys
import time
from urllib.parse import urlencode

from adapters.p34_host.http import PublicHTTP, PinnedTransport, remaining
from adapters.web_search.transport import HTTPResponse
from ..occurrence import valid_cursor
from ._common import positive_budget, timeout_budget


ENDPOINTS = {
    'openalex': 'https://api.openalex.org/works',
    'crossref': 'https://api.crossref.org/works',
}
ERROR_CODES = frozenset(('invalid_endpoint', 'invalid_request', 'body_limit',
    'redirect_blocked', 'unsafe_address', 'peer_mismatch', 'dns_unavailable',
    'response_invalid', 'transport_failed'))
ERROR_MAP = {
    'byte_limit': 'body_limit',
    'redirect_blocked': 'redirect_blocked',
    'unsafe_address': 'unsafe_address',
    'peer_mismatch': 'peer_mismatch',
    'dns_unavailable': 'dns_unavailable',
    'dns_limit': 'dns_unavailable',
}


def resolve(host, port, *, deadline):
    """Same killable DNS boundary as PublicHTTP, with read-only Python child.

    -I ignores Python environment flags, so -B must be explicit. No ambient
    proxy/config/credentials or stdin is inherited by this isolated helper.
    """
    code = ('import socket,json,sys; print(json.dumps(list(dict.fromkeys('
            'x[4][0] for x in socket.getaddrinfo(sys.argv[1],int(sys.argv[2]),'
            'type=socket.SOCK_STREAM)))))')
    try:
        child = subprocess.run([sys.executable, '-I', '-B', '-c', code, host, str(port)],
            env={}, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=remaining(deadline), check=True)
        if len(child.stdout) > 65536:
            raise ValueError('dns_limit')
        values = json.loads(child.stdout)
        if (not isinstance(values, list) or len(values) > 128
                or any(not isinstance(ip, str) for ip in values)):
            raise ValueError('dns_limit')
        remaining(deadline)
        return values
    except subprocess.TimeoutExpired:
        raise TimeoutError('dns_deadline') from None
    except (subprocess.SubprocessError, ValueError, UnicodeError):
        raise ValueError('dns_unavailable') from None


class NativeHTTPError(ValueError):
    def __init__(self, code):
        self.code = code if code in ERROR_CODES else 'transport_failed'
        super().__init__(self.code)


class NativeHTTP:
    """One anonymous GET to one provider endpoint; fresh deadline per invocation."""
    def __init__(self, provider, *, transport=None, resolver=None):
        if provider not in ENDPOINTS:
            raise ValueError('native_provider_required')
        self.endpoint = ENDPOINTS[provider]
        self.provider = provider
        self.http = PublicHTTP(transport=transport if transport is not None else PinnedTransport(),
                               resolver=resolver if resolver is not None else resolve)

    async def get(self, url, *, params, headers, timeout_s, max_bytes):
        if not isinstance(url, str) or url != self.endpoint:
            raise NativeHTTPError('invalid_endpoint')
        try:
            timeout_budget({'timeout_s': timeout_s})
            positive_budget({'max_bytes': max_bytes}, 'max_bytes', 200000)
            query_key, count_key = ('search', 'per-page') if self.provider == 'openalex' else ('query', 'rows')
            if not isinstance(params, Mapping) or set(params) != {query_key, count_key, 'cursor'}:
                raise ValueError('invalid_params')
            params = dict(params)
            query, cursor = params[query_key], params['cursor']
            if (not isinstance(query, str) or not query.strip() or len(query) > 8000
                    or any(ord(c) < 32 or ord(c) == 127 for c in query)
                    or not isinstance(cursor, str) or not valid_cursor(cursor)):
                raise ValueError('invalid_params')
            positive_budget(params, count_key, 100)
            if not isinstance(headers, Mapping):
                raise ValueError('invalid_headers')
            headers = dict(headers)
            if (any(not isinstance(k, str) or k.lower() not in ('accept', 'user-agent')
                    or not isinstance(v, str) or not v.strip() or len(v) > 512
                    or any(ord(c) < 32 or ord(c) == 127 for c in v) for k, v in headers.items())
                    or len({k.lower() for k in headers}) != len(headers)):
                raise ValueError('invalid_headers')
            target = self.endpoint + '?' + urlencode(params)
        except (ValueError, TypeError, UnicodeError):
            raise NativeHTTPError('invalid_request') from None
        # Start the absolute deadline before executor scheduling. A cancelled or
        # delayed queued worker cannot start a request after this budget expires.
        deadline = time.monotonic() + timeout_s
        return await asyncio.to_thread(self._get, target, headers, max_bytes, deadline)

    def _get(self, target, headers, max_bytes, deadline):
        try:
            status, response_headers, body = self.http.bytes(target, headers=headers,
                max_bytes=max_bytes, timeout_s=remaining(deadline))
            return HTTPResponse(status, response_headers, body)
        except TimeoutError:
            raise
        except (ValueError, OSError, http.client.HTTPException) as error:
            # The watchdog may interrupt reads with OSError instead of timeout.
            if time.monotonic() >= deadline:
                raise TimeoutError('native_http_deadline') from None
            if isinstance(error, ValueError):
                code = ERROR_MAP.get(str(error), 'response_invalid')
            else:
                code = 'response_invalid' if isinstance(error, http.client.HTTPException) else 'transport_failed'
            raise NativeHTTPError(code) from None
