"""Minimal Google Calendar v3 client over urllib.

Credentials are an authorized-user JSON (client_id, client_secret, refresh_token), the
file Hermes's google-workspace setup writes. The access token is refreshed in memory
and never written back or logged.

Outcomes are kept apart:
  GoogleNotFound   404/410: the event is gone on Google's side
  GoogleConflict   409: an event with that id already exists (a retried insert)
  GoogleRejected   any other 4xx: nothing was applied
  GoogleUnknown    network failure, timeout, 5xx, 429: may or may not have applied
"""
from __future__ import annotations

import json
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"


class GoogleError(Exception):
    def __init__(self, status, message):
        super().__init__("google http %s: %s" % (status, message))
        self.status = status


class GoogleNotFound(GoogleError):
    pass


class GoogleConflict(GoogleError):
    pass


class GoogleRejected(GoogleError):
    pass


class GoogleUnknown(Exception):
    pass


def urllib_http(method, url, headers, body, timeout_s):
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=timeout_s) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except (URLError, TimeoutError, OSError) as exc:
        raise GoogleUnknown("network: %s" % type(exc).__name__) from None


class CalendarClient:
    def __init__(self, credentials, calendar_id, http=urllib_http, timeout_s=15.0, clock=time.monotonic):
        for key in ("client_id", "client_secret", "refresh_token"):
            if not credentials.get(key):
                raise ValueError("credentials missing %s" % key)
        self._creds = credentials
        self.calendar_id = calendar_id
        self._http, self._timeout_s, self._clock = http, timeout_s, clock
        self._token, self._expires = None, 0.0

    def _access_token(self):
        if self._token and self._clock() < self._expires:
            return self._token
        body = urlencode({"client_id": self._creds["client_id"], "client_secret": self._creds["client_secret"],
                          "refresh_token": self._creds["refresh_token"],
                          "grant_type": "refresh_token"}).encode()
        status, raw = self._http("POST", self._creds.get("token_uri") or TOKEN_URL,
                                 {"Content-Type": "application/x-www-form-urlencoded"}, body, self._timeout_s)
        if status >= 500:
            raise GoogleUnknown("token endpoint http %d" % status)
        data = json.loads(raw or b"{}")
        if status != 200 or "access_token" not in data:
            # never echo the response body: it can carry token material
            raise GoogleRejected(status, "token refresh failed (%s)" % data.get("error", "unknown"))
        self._token = data["access_token"]
        self._expires = self._clock() + max(60, int(data.get("expires_in", 3600)) - 120)
        return self._token

    def _call(self, method, path, payload=None, query=None, base=API):
        # query may be a dict or a list of pairs (a repeated parameter such as metadataHeaders)
        url = base + path + ("?" + urlencode(query) if query else "")
        headers = {"Authorization": "Bearer " + self._access_token(),
                   "Content-Type": "application/json; charset=utf-8"}
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        status, raw = self._http(method, url, headers, body, self._timeout_s)
        if status in (429,) or status >= 500:
            raise GoogleUnknown("http %d" % status)
        if status in (404, 410):
            raise GoogleNotFound(status, "not found")
        if status == 409:
            raise GoogleConflict(status, "already exists")
        if status >= 400:
            try:
                message = json.loads(raw).get("error", {}).get("message", "")
            except ValueError:
                message = ""
            raise GoogleRejected(status, message[:200])
        return json.loads(raw) if raw else {}

    def _events(self):
        return "/calendars/%s/events" % quote(self.calendar_id, safe="")

    def insert(self, event):
        return self._call("POST", self._events(), event)

    def get(self, event_id):
        return self._call("GET", "%s/%s" % (self._events(), event_id))

    def update(self, event_id, event):
        return self._call("PUT", "%s/%s" % (self._events(), event_id), event)

    def delete(self, event_id):
        self._call("DELETE", "%s/%s" % (self._events(), event_id))


class GoogleApi(CalendarClient):
    """The same credentials, token handling and outcome classes, for any Google REST API
    addressed by absolute URL (Gmail, Drive). Read-only callers use ``fetch``."""

    def __init__(self, credentials, http=urllib_http, timeout_s=15.0, clock=time.monotonic):
        super().__init__(credentials, None, http=http, timeout_s=timeout_s, clock=clock)

    def fetch(self, url, query=None):
        return self._call("GET", "", query=query, base=url)

    def post(self, url, payload, query=None):
        return self._call("POST", "", payload=payload, query=query, base=url)

    def fetch_raw(self, url, query=None, limit=20 * 1024 * 1024):
        """Bytes of a download or export (Drive file contents). Same outcome classes."""
        full = url + ("?" + urlencode(query) if query else "")
        status, raw = self._http("GET", full, {"Authorization": "Bearer " + self._access_token()}, None,
                                 self._timeout_s)
        if status in (429,) or status >= 500:
            raise GoogleUnknown("http %d" % status)
        if status in (404, 410):
            raise GoogleNotFound(status, "not found")
        if status >= 400:
            raise GoogleRejected(status, "download refused")
        return raw[:limit]
