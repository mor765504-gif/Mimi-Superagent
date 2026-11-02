"""Minimal Lark Open API client for sending and updating interactive cards.

Credentials come from the caller (the same Lark app Hermes uses; FEISHU_DOMAIN=lark means
open.larksuite.com). They are never logged or put in exception text.

Outcomes are kept apart on purpose:
  success           the API returned code 0
  LarkRejected      the API answered with an error: nothing was applied
  LarkUnknown       network failure, timeout, 5xx or rate limit: it may or may not have
                    been applied; retry with the same uuid (send) or a later update
"""
from __future__ import annotations

import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE_URLS = {"lark": "https://open.larksuite.com", "feishu": "https://open.feishu.cn"}
# PATCH on a message that can no longer be updated: recalled, older than 14 days, deleted.
REPLACEABLE_CODES = frozenset({230011, 230031, 230110})
RATE_LIMIT_CODES = frozenset({230020, 99991400})


class LarkRejected(Exception):
    def __init__(self, code, message):
        super().__init__("lark code %s: %s" % (code, message))
        self.code = code

    @property
    def replaceable(self):
        return self.code in REPLACEABLE_CODES


class LarkUnknown(Exception):
    pass


def urllib_http(method, url, headers, body, timeout_s):
    try:
        with urlopen(Request(url, data=body, headers=headers, method=method), timeout=timeout_s) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()
    except (URLError, TimeoutError, OSError) as exc:
        raise LarkUnknown("network: %s" % type(exc).__name__) from None


class LarkClient:
    def __init__(self, app_id, app_secret, domain="lark", http=urllib_http, timeout_s=10.0, clock=time.monotonic):
        self._app_id, self._app_secret = app_id, app_secret
        self.base_url = BASE_URLS[domain]
        self._http, self._timeout_s, self._clock = http, timeout_s, clock
        self._token, self._token_expires = None, 0.0

    def _call(self, method, path, payload, auth=True):
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if auth:
            headers["Authorization"] = "Bearer " + self._tenant_token()
        status, raw = self._http(method, self.base_url + path, headers,
                                 json.dumps(payload, ensure_ascii=False).encode("utf-8"), self._timeout_s)
        if status >= 500:
            raise LarkUnknown("http %d" % status)
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise LarkUnknown("unparseable response (http %d)" % status) from None
        code = body.get("code")
        if code == 0:
            return body
        if code in RATE_LIMIT_CODES or status == 429:
            raise LarkUnknown("rate limited (code %s)" % code)
        raise LarkRejected(code, body.get("msg") or "http %d" % status)

    def _tenant_token(self):
        if self._token and self._clock() < self._token_expires:
            return self._token
        body = self._call("POST", "/open-apis/auth/v3/tenant_access_token/internal",
                          {"app_id": self._app_id, "app_secret": self._app_secret}, auth=False)
        self._token = body["tenant_access_token"]
        self._token_expires = self._clock() + max(60, int(body.get("expire", 0)) - 300)
        return self._token

    def send_card(self, chat_id, card, uuid):
        """New message; ``uuid`` makes a retry within an hour deliver at most once."""
        body = self._call("POST", "/open-apis/im/v1/messages?receive_id_type=chat_id", {
            "receive_id": chat_id, "msg_type": "interactive",
            "content": json.dumps(card, ensure_ascii=False), "uuid": uuid})
        return body["data"]["message_id"]

    def update_card(self, message_id, card):
        self._call("PATCH", "/open-apis/im/v1/messages/%s" % message_id,
                   {"content": json.dumps(card, ensure_ascii=False)})
