"""Outbound alert channels. Host-locked, no redirects, errors never carry secrets."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional, Tuple


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _default_opener():
    return urllib.request.build_opener(_NoRedirect).open


def _error_code(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f'http_{exc.code}'
    return type(exc).__name__  # never str(exc): URLs carry the bot token


class Telegram:
    HOST = 'api.telegram.org'

    def __init__(self, token: str, chat_id: str, opener=None, timeout: int = 15):
        self.token, self.chat_id, self.timeout = (token or '').strip(), str(chat_id or '').strip(), timeout
        self._open = opener or _default_opener()

    @property
    def configured(self) -> bool:
        return bool(self.token and self.chat_id)

    def send(self, text: str) -> Tuple[bool, Optional[str]]:
        if not self.configured:
            return False, 'telegram_not_configured'
        url = f'https://{self.HOST}/bot{self.token}/sendMessage'
        body = json.dumps({'chat_id': self.chat_id, 'text': text[:3500], 'disable_web_page_preview': True}).encode()
        request = urllib.request.Request(url, data=body, method='POST', headers={'Content-Type': 'application/json'})
        try:
            with self._open(request, timeout=self.timeout) as response:
                payload = json.loads(response.read(65536) or b'{}')
            return (True, None) if payload.get('ok') else (False, 'telegram_not_ok')
        except Exception as exc:  # noqa: BLE001 - alerting must never crash the probe
            return False, _error_code(exc)


class Healthchecks:
    HOSTS = ('hc-ping.com',)

    def __init__(self, ping_url: str, opener=None, timeout: int = 10):
        self.url = (ping_url or '').strip().rstrip('/')
        if self.url:
            parts = urllib.parse.urlsplit(self.url)
            if parts.scheme != 'https' or parts.hostname not in self.HOSTS:
                raise ValueError('healthchecks_host_not_allowed')
        self._open = opener or _default_opener()
        self.timeout = timeout

    def ping(self, fail: bool = False, message: str = '') -> Tuple[bool, Optional[str]]:
        if not self.url:
            return False, 'healthchecks_not_configured'
        url = self.url + ('/fail' if fail else '')
        request = urllib.request.Request(url, data=message[:1000].encode() if message else None,
                                         method='POST' if message else 'GET')
        try:
            with self._open(request, timeout=self.timeout):
                return True, None
        except Exception as exc:  # noqa: BLE001
            return False, _error_code(exc)
