"""One native WPE WebDriver session per Lima stdio subprocess.

The guest owns its temporary profile and WebDriver endpoint. No endpoint, arbitrary
script, shell command, profile reuse, or attach operation is exposed to callers.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
import re
from typing import Any

from .engine import BrowserEnvironmentBinding, EnvironmentTransportError
from .wpe_guest_agent import InputRejected, _is_non_loopback_http_url, key_actions


class LimaWebDriverBackend:
    def __init__(self, *, instance_name: str = 'mimi-v18-guest') -> None:
        if not isinstance(instance_name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,62}', instance_name):
            raise ValueError('invalid Lima instance name')
        self.instance_name = instance_name
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._sequence = 0
        self._session_id: str | None = None
        self._navigation_url: str | None = None
        self._closed = False

    @staticmethod
    def _error(code: str = 'WPE_BACKEND_UNAVAILABLE') -> EnvironmentTransportError:
        # Never interpolate guest errors, URLs, page text or process stderr.
        return EnvironmentTransportError(503, code, 'native WPE operation unconfirmed; session closed')

    async def _dispose(self) -> None:
        process, self._process = self._process, None
        self._closed = True
        self._navigation_url = None
        if process is None:
            return
        if process.stdin:
            process.stdin.close()  # EOF lets the guest reap its browser/profile first.
        try:
            await asyncio.wait_for(process.wait(), timeout=6)
        except asyncio.TimeoutError:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except asyncio.TimeoutError:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()

    async def _request(self, op: str, **params: Any) -> Any:
        process = self._process
        if self._closed or process is None or process.stdin is None or process.stdout is None:
            raise self._error()
        self._sequence += 1
        seq = self._sequence
        error_code = 'WPE_BACKEND_UNAVAILABLE'
        try:
            packet = json.dumps({'id': seq, 'op': op, 'params': params}, ensure_ascii=True).encode() + b'\n'
            if len(packet) > 2_000_000:
                raise ValueError('request too large')
            process.stdin.write(packet)
            await asyncio.wait_for(process.stdin.drain(), timeout=5)
            line = await asyncio.wait_for(process.stdout.readline(), timeout=50)
            reply = json.loads(line)
            if (isinstance(reply, dict) and type(reply.get('id')) is int and reply['id'] == seq
                    and reply.get('ok') is False and reply.get('error') == 'input_rejected'
                    and op == 'key'):
                raise InputRejected()
            if not isinstance(reply, dict) or reply.get('id') != seq or reply.get('ok') is not True:
                error_code = 'WPE_OPERATION_UNSUPPORTED' if isinstance(reply, dict) and reply.get('error') == 'unsupported' else 'WPE_BACKEND_UNAVAILABLE'
                raise self._error(error_code)
            return reply['result']
        except asyncio.CancelledError:
            await asyncio.shield(self._dispose())
            raise
        except InputRejected:
            raise EnvironmentTransportError(400, 'WPE_OPERATION_UNSUPPORTED', 'unsupported key') from None
        except Exception:
            await self._dispose()
            raise self._error(error_code) from None

    async def prepare(self, *, environment: BrowserEnvironmentBinding | None,
                      session_id: str, profile_dir: str | None,
                      viewport: dict[str, int], wpe_platform: str) -> dict[str, Any]:
        async with self._lock:
            if self._session_id is not None or self._closed:
                raise self._error('WPE_SESSION_ALREADY_BOUND')
            if not isinstance(session_id, str) or not session_id:
                raise ValueError('session id required')
            if environment is not None and environment.session_id != session_id:
                raise ValueError('session binding mismatch')
            if wpe_platform != 'headless':
                raise ValueError('native Lima backend requires headless platform')
            # profile_dir is a host hint only; never read/reuse another session's profile.
            if set(viewport) != {'width', 'height'} or any(type(v) is not int or not 1 <= v <= 8192 for v in viewport.values()):
                raise ValueError('invalid viewport')
            self._session_id = session_id
            code = Path(__file__).with_name('wpe_guest_agent.py').read_text(encoding='utf-8')
            try:
                self._process = await asyncio.create_subprocess_exec(
                    'limactl', 'shell', self.instance_name, '--', 'python3', '-u', '-c', code,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, limit=32 * 1024 * 1024,
                    env={k: v for k, v in os.environ.items()
                         if k in {'PATH', 'HOME', 'LIMA_HOME', 'USER', 'LOGNAME', 'TMPDIR'}})
                return await self._request('prepare', viewport=viewport)
            except asyncio.CancelledError:
                await asyncio.shield(self._dispose())
                raise
            except Exception:
                await self._dispose()
                raise self._error() from None

    async def _call(self, op: str, **params: Any) -> Any:
        async with self._lock:
            return await self._request(op, **params)

    async def navigate(self, url: str) -> dict[str, Any]:
        async with self._lock:
            result = await self._request('navigate', url=url)
            self._navigation_url = url
            return result

    async def screenshot(self) -> bytes:
        encoded = await self._call('screenshot')
        try:
            frame = base64.b64decode(encoded, validate=True)
            if not frame.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('invalid screenshot')
            return frame
        except Exception:
            await self.close()
            raise self._error() from None

    async def observe_tree(self) -> dict[str, Any]:
        return await self._call('observe_tree')

    async def click(self, x: float, y: float) -> dict[str, Any]:
        return await self._call('click', x=x, y=y)

    async def move(self, x: float, y: float) -> dict[str, Any]:
        return await self._call('move', x=x, y=y)

    async def mouse_down(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        return await self._call('mouse_down', x=x, y=y, button=button)

    async def mouse_up(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        return await self._call('mouse_up', x=x, y=y, button=button)

    async def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict[str, Any]:
        return await self._call('drag', x1=x1, y1=y1, x2=x2, y2=y2)

    async def key(self, key: str) -> dict[str, Any]:
        try:
            key_actions(key)
        except InputRejected:
            raise EnvironmentTransportError(400, 'WPE_OPERATION_UNSUPPORTED', 'unsupported key') from None
        return await self._call('key', key=key)

    async def type_text(self, text: str) -> dict[str, Any]:
        return await self._call('type_text', text=text)

    async def scroll(self, dx: int, dy: int) -> dict[str, Any]:
        return await self._call('scroll', dx=dx, dy=dy)

    async def current_url(self) -> str:
        async with self._lock:
            result = await self._request('current_url')
            # Exact readback of a caller-known URL without transporting unknown
            # query/fragment secrets from the page. Observation stays redacted.
            try:
                if (not isinstance(result, dict)
                        or type(result.get('matches_requested')) is not bool
                        or not isinstance(result.get('url'), str)):
                    raise ValueError('invalid readback')
                if 'same_site_redirect' in result and type(result['same_site_redirect']) is not bool:
                    raise ValueError('invalid readback')
                if result['matches_requested'] is True and self._navigation_url is not None:
                    return self._navigation_url
                if self._navigation_url is not None and result['url'] == self._navigation_url:
                    # Redaction must never turn a real URL mismatch into equality.
                    raise ValueError('redacted readback mismatch')
                readback = result['url']
                if readback == 'about:blank':
                    if self._navigation_url not in (None, 'about:blank'):
                        raise ValueError('unexpected about:blank readback')
                    return readback
                if not _is_non_loopback_http_url(readback):
                    raise ValueError('invalid redirect readback')
                if 'same_site_redirect' in result and result['same_site_redirect'] is not True:
                    raise ValueError('invalid redirect readback')
                return readback
            except Exception:
                await self._dispose()
                raise self._error('WPE_URL_READBACK_UNCONFIRMED') from None

    async def window_info(self) -> dict[str, Any]:
        return await self._call('window_info')

    async def close(self) -> None:
        async with self._lock:
            await self._dispose()
