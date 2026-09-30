"""Signed Binance REST client, stdlib only.

Only the binance-agent daemon constructs a Client; the key pair never leaves this
process. Each Client carries one role (reader or executor) and refuses any
(method, path) outside that role's list, so a reader key can never place an
order and the executor can only touch order endpoints.
"""
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = 'https://api.binance.com'
RECV_WINDOW = 5000
TIMEOUT = 10

PUBLIC = {'/api/v3/ping', '/api/v3/time', '/api/v3/exchangeInfo', '/api/v3/ticker/price'}
READER = {
    ('GET', '/api/v3/account'), ('GET', '/sapi/v1/account/apiRestrictions'), ('GET', '/api/v3/openOrders'),
    ('GET', '/api/v3/allOrders'), ('GET', '/api/v3/myTrades'), ('GET', '/sapi/v1/equity/market/exchangeInfo'),
    ('GET', '/sapi/v1/equity/market/quote'), ('GET', '/sapi/v1/equity/trade/history'),
}
EXECUTOR = {
    ('GET', '/sapi/v1/account/apiRestrictions'), ('POST', '/api/v3/order/test'), ('POST', '/api/v3/order'),
    ('GET', '/api/v3/order'),
}
ROLES = {'reader': READER, 'executor': EXECUTOR}
_SIGNATURE = re.compile(r'signature=[0-9a-fA-F]+')


class BinanceError(Exception):
    """Binance answered and refused: the request definitely did not take effect."""

    def __init__(self, status, code, msg):
        super().__init__('HTTP %s code %s: %s' % (status, code, msg))
        self.status, self.code, self.msg = status, code, msg


class Unknown(Exception):
    """No definite answer (timeout, connection drop, 5xx): the request may have reached Binance."""


def mask(key):
    return key[:4] + '****' + key[-4:] if key and len(key) > 8 else '****'


def sign(secret, query):
    return hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()


def urllib_transport(method, url, headers, timeout):
    req = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors='replace')
    except (urllib.error.URLError, OSError) as exc:
        raise Unknown('%s: %s' % (type(exc).__name__, _SIGNATURE.sub('signature=<hidden>', str(exc))))


class Client:
    def __init__(self, api_key, api_secret, role, transport=urllib_transport, clock=time.time, base=BASE):
        if role not in ROLES:
            raise ValueError('unknown role %r' % role)
        self._key, self._secret, self.role = api_key, api_secret, role
        self.key_masked = mask(api_key)
        self._transport, self._clock, self._base = transport, clock, base
        self.offset_ms = 0

    def same_key(self, other):
        return other is not None and self._key == other._key

    def scrub_pairs(self):
        """(value, replacement) the daemon applies to anything it prints or returns."""
        return [(v, r) for v, r in ((self._key, self.key_masked), (self._secret, '<secret>')) if v]

    def now_ms(self):
        return int(self._clock() * 1000) + self.offset_ms

    def sync_time(self):
        server = self.public('/api/v3/time')['serverTime']
        self.offset_ms = int(server) - int(self._clock() * 1000)
        return self.offset_ms

    def public(self, path, params=None):
        if path not in PUBLIC:
            raise PermissionError('%s is not a public endpoint' % path)
        return self._send('GET', path, params or {}, keyed=False, signed=False)

    def keyed(self, path, params=None):
        """MARKET_DATA endpoints: API key header, no signature."""
        self._allow('GET', path)
        return self._send('GET', path, params or {}, keyed=True, signed=False)

    def signed(self, method, path, params=None):
        self._allow(method, path)
        return self._send(method, path, params or {}, keyed=True, signed=True)

    def _allow(self, method, path):
        if (method, path) not in ROLES[self.role]:
            raise PermissionError('%s key may not call %s %s' % (self.role, method, path))

    def _send(self, method, path, params, keyed, signed):
        params = [(k, v) for k, v in params.items() if v is not None]
        sent_ms = None
        if signed:
            sent_ms = self.now_ms()
            params += [('recvWindow', RECV_WINDOW), ('timestamp', sent_ms)]
        query = urllib.parse.urlencode(params)
        if signed:
            query += '&signature=' + sign(self._secret, query)
        url = self._base + path + ('?' + query if query else '')
        headers = {'X-MBX-APIKEY': self._key} if keyed else {}
        status, body = self._transport(method, url, headers, TIMEOUT)
        if status >= 500:
            raise Unknown('HTTP %s from Binance' % status)
        try:
            data = json.loads(body) if body else {}
        except ValueError:
            raise Unknown('HTTP %s with a non-JSON body' % status)
        if status >= 400:
            code = data.get('code') if isinstance(data, dict) else None
            msg = data.get('msg') if isinstance(data, dict) else body[:200]
            raise BinanceError(status, code, msg)
        return data
