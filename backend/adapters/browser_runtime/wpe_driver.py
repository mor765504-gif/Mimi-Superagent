"""Native WPE WebKit 2.54.x + WPEPlatform driver (no Chromium, no CDP shim)."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import math
import os
from pathlib import Path
import shlex
import struct
import subprocess
import time
import uuid
from typing import Any, Awaitable, Callable, Mapping, Protocol, Sequence
import zlib

from .engine import (
    BrowserEnvironmentBinding,
    EnvironmentTransportError,
    validate_environment_binding,
    write_verified_handoff_file,
)
from .perception import PerceptionSnapshot, normalize_atspi_tree
from .selkies_stream import PointerTelemetryTracker
from .wpe_guest_agent import InputRejected, _is_non_loopback_http_url, key_actions

WPE_ENGINE_FAMILY = 'wpe-webkit'
WPE_TARGET_SERIES = '2.54.x'
SUPPORTED_WPE_PLATFORMS = frozenset({'wayland', 'headless'})


def _is_production_wpe_mode(*, production: bool | None = None, require_real_backend: bool = False) -> bool:
    if production is False and not require_real_backend:
        return False
    if bool(production) or bool(require_real_backend):
        return True
    return os.environ.get('MIMI_PRODUCTION', '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _png_bytes(width: int = 16, height: int = 16, rgb: tuple[int, int, int] = (24, 96, 180)) -> bytes:
    """Create a valid minimal PNG frame for deterministic driver/fallback tests."""
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)

    row = b'\x00' + bytes(rgb) * width
    return (
        b'\x89PNG\r\n\x1a\n'
        + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
        + chunk(b'IDAT', zlib.compress(row * height))
        + chunk(b'IEND', b'')
    )


class WPEBackendProtocol(Protocol):
    """Native WPE WebKit 2.54.x backend contract (never CDP)."""

    async def prepare(
        self,
        *,
        environment: BrowserEnvironmentBinding | None,
        session_id: str,
        profile_dir: str | None,
        viewport: dict[str, int],
        wpe_platform: str,
    ) -> dict[str, Any]: ...

    async def navigate(self, url: str) -> dict[str, Any]: ...
    async def screenshot(self) -> bytes: ...
    async def observe_tree(self) -> dict[str, Any]: ...
    async def click(self, x: float, y: float) -> dict[str, Any]: ...
    async def key(self, key: str) -> dict[str, Any]: ...
    async def type_text(self, text: str) -> dict[str, Any]: ...
    async def scroll(self, dx: int, dy: int) -> dict[str, Any]: ...
    async def current_url(self) -> str: ...
    async def window_info(self) -> dict[str, Any]: ...
    async def close(self) -> None: ...


class InMemoryWPEBackend:
    """Deterministic WPE WebKit 2.54.x + AT-SPI backend fixture for unit/contract tests."""

    def __init__(
        self,
        *,
        wpe_version: str = '2.54.3',
        wpe_platform: str = 'wayland',
        gpu_accel: bool = False,
        initial_url: str = 'about:blank',
        initial_title: str = 'Mimi Browser (WPE)',
        elements: Sequence[Mapping[str, Any]] | None = None,
        viewport: Mapping[str, int] | None = None,
        fail_on_action: str | None = None,
        mismatch_on_action: bool = False,
    ) -> None:
        self.wpe_version = wpe_version
        self.wpe_platform = wpe_platform
        self.gpu_accel = bool(gpu_accel)
        self.url = initial_url
        self.title = initial_title
        self.viewport = dict(viewport or {'width': 1280, 'height': 800})
        self.elements = [deepcopy(dict(el)) for el in (elements or ())]
        self.fail_on_action = fail_on_action
        self.mismatch_on_action = mismatch_on_action
        self.calls: list[tuple[str, Any]] = []
        self.closed = False
        self._frame_tick = 0
        self._window_id = 101
        self.cursor = {'x': 0.0, 'y': 0.0, 'button_down': False}

    async def prepare(
        self,
        *,
        environment: BrowserEnvironmentBinding | None,
        session_id: str,
        profile_dir: str | None,
        viewport: dict[str, int],
        wpe_platform: str,
    ) -> dict[str, Any]:
        self.viewport = dict(viewport)
        self.wpe_platform = wpe_platform
        self.calls.append(('prepare', {'session_id': session_id, 'profile_dir': profile_dir}))
        return {
            'engine_family': WPE_ENGINE_FAMILY,
            'wpe_version': self.wpe_version,
            'wpe_platform': self.wpe_platform,
            'atspi_available': True,
            'gpu_accel': self.gpu_accel,
            'window_id': self._window_id,
            'cdp_enabled': False,
        }

    async def navigate(self, url: str) -> dict[str, Any]:
        self.calls.append(('navigate', url))
        if self.fail_on_action == 'navigate':
            raise RuntimeError('wpe_navigation_timeout')
        if not self.mismatch_on_action:
            self.url = url
        self._frame_tick += 1
        self._window_id += 1
        return {'url': self.url, 'title': self.title, 'window_id': self._window_id}

    async def screenshot(self) -> bytes:
        self.calls.append(('screenshot', self._frame_tick))
        w = int(self.viewport.get('width', 1280))
        h = int(self.viewport.get('height', 800))
        rgb = ((20 + self._frame_tick * 17) % 250, 90, 175)
        return _png_bytes(width=min(w, 64), height=min(h, 64), rgb=rgb)

    async def observe_tree(self) -> dict[str, Any]:
        self.calls.append(('observe_tree', self.url))
        return {
            'url': self.url,
            'title': self.title,
            'atspi_available': True,
            'elements': deepcopy(self.elements),
        }

    async def move(self, x: float, y: float) -> dict[str, Any]:
        self.calls.append(('move', (x, y)))
        if self.fail_on_action == 'move':
            raise RuntimeError('wpe_move_unconfirmed')
        self.cursor['x'] = float(x)
        self.cursor['y'] = float(y)
        self._frame_tick += 1
        return {'moved': [float(x), float(y)]}

    async def mouse_down(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        self.calls.append(('mouse_down', (x, y, button)))
        if self.fail_on_action == 'mouse_down':
            raise RuntimeError('wpe_mouse_down_unconfirmed')
        self.cursor = {'x': float(x), 'y': float(y), 'button_down': True}
        self._frame_tick += 1
        return {'down': [float(x), float(y)], 'button': button}

    async def mouse_up(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        self.calls.append(('mouse_up', (x, y, button)))
        if self.fail_on_action == 'mouse_up':
            raise RuntimeError('wpe_mouse_up_unconfirmed')
        self.cursor = {'x': float(x), 'y': float(y), 'button_down': False}
        self._frame_tick += 1
        return {'up': [float(x), float(y)], 'button': button}

    async def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict[str, Any]:
        self.calls.append(('drag', (x1, y1, x2, y2)))
        if self.fail_on_action == 'drag':
            raise RuntimeError('wpe_drag_unconfirmed')
        self.cursor = {'x': float(x2), 'y': float(y2), 'button_down': False}
        self._frame_tick += 1
        return {'dragged': [[float(x1), float(y1)], [float(x2), float(y2)]]}

    async def click(self, x: float, y: float) -> dict[str, Any]:
        self.calls.append(('click', (x, y)))
        if self.fail_on_action == 'click':
            raise RuntimeError('wpe_click_unconfirmed')
        self.cursor = {'x': float(x), 'y': float(y), 'button_down': False}
        self._frame_tick += 1
        return {'clicked': [x, y]}

    async def key(self, key: str) -> dict[str, Any]:
        self.calls.append(('key', key))
        if self.fail_on_action == 'key':
            raise RuntimeError('wpe_key_unconfirmed')
        self._frame_tick += 1
        return {'key': key}

    async def type_text(self, text: str) -> dict[str, Any]:
        self.calls.append(('type', len(text)))
        if self.fail_on_action == 'type':
            raise RuntimeError('wpe_type_unconfirmed')
        for el in self.elements:
            if el.get('focused'):
                el['value'] = text
        self._frame_tick += 1
        return {'typed_len': len(text)}

    async def scroll(self, dx: int, dy: int) -> dict[str, Any]:
        self.calls.append(('scroll', (dx, dy)))
        if self.fail_on_action == 'scroll':
            raise RuntimeError('wpe_scroll_unconfirmed')
        self._frame_tick += 1
        return {'dx': dx, 'dy': dy}

    async def current_url(self) -> str:
        return self.url

    async def window_info(self) -> dict[str, Any]:
        return {
            'window_id': self._window_id,
            'title': self.title,
            'url': self.url,
            'viewport': dict(self.viewport),
            'wpe_platform': self.wpe_platform,
        }

    async def close(self) -> None:
        self.closed = True
        self.calls.append(('close', None))


class LimaWPEBackend:
    """Lima guest WPE backend over `limactl shell`.

    Stock Cog/WPEWebDriver installation alone does not provide this backend's
    probe or input runner. The caller must provision the probe and bind a runner
    to its authorized browser session; this class does not discover or attach to
    arbitrary WebDriver sessions. A runner must acknowledge the requested action
    only after confirming it, or raise when its outcome is unknown.
    """

    def __init__(
        self,
        *,
        instance_name: str = 'mimi-v18-guest',
        rootfs_path: str = '/var/lib/mimi-wpe-rootfs',
        probe_bin: str = '/usr/local/bin/mimi-wpe-probe',
        limactl_bin: str = 'limactl',
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
        input_runner: Callable[..., Any] | None = None,
        production: bool | None = None,
        require_real_backend: bool = False,
    ) -> None:
        self.instance_name = instance_name
        self.rootfs_path = rootfs_path
        self.probe_bin = probe_bin
        self.limactl_bin = limactl_bin
        self._runner = runner or (lambda argv, timeout=20.0: subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        ))
        self._input_runner = input_runner
        self._production = production
        self._require_real_backend = bool(require_real_backend)
        self._url = 'about:blank'
        self._title = 'Mimi Browser (WPE)'
        self._viewport = {'width': 1280, 'height': 800}
        self._last_png: bytes = _png_bytes(16, 16)
        self._last_elements: list[dict[str, Any]] = []
        self._wpe_version = '2.54.3'
        self._wpe_platform = 'wayland'
        self._window_id = 1
        self._atspi_available = False

    def _guest_exec(self, script_cmd: str, *, timeout: float = 20.0) -> subprocess.CompletedProcess[str]:
        return self._runner(
            [self.limactl_bin, 'shell', self.instance_name, '--', 'bash', '-lc', script_cmd],
            timeout=timeout,
        )

    async def prepare(
        self,
        *,
        environment: BrowserEnvironmentBinding | None,
        session_id: str,
        profile_dir: str | None,
        viewport: dict[str, int],
        wpe_platform: str,
    ) -> dict[str, Any]:
        self._viewport = dict(viewport)
        self._wpe_platform = wpe_platform
        cmd = (
            f'sudo chroot {shlex.quote(self.rootfs_path)} dpkg-query -W '
            "-f='${Package}=${Version}\\n' libwpewebkit-2.0-1 weston at-spi2-core 2>/dev/null || true"
        )
        proc = await asyncio.to_thread(self._guest_exec, cmd, timeout=15.0)
        if proc.returncode != 0:
            raise EnvironmentTransportError(503, 'VM_TRANSPORT_UNAVAILABLE', proc.stderr.strip() or 'lima shell failed')
        pkgs: dict[str, str] = {}
        for line in (proc.stdout or '').splitlines():
            if '=' in line:
                k, v = line.strip().split('=', 1)
                pkgs[k] = v
        wpe_ver = pkgs.get('libwpewebkit-2.0-1', '')
        if not wpe_ver.startswith('2.54.'):
            raise EnvironmentTransportError(
                503,
                'WPE_VERSION_UNSUPPORTED',
                f'expected libwpewebkit-2.0-1 2.54.x in guest, found {wpe_ver or "missing"}',
            )
        self._wpe_version = wpe_ver
        self._atspi_available = 'at-spi2-core' in pkgs
        return {
            'engine_family': WPE_ENGINE_FAMILY,
            'wpe_version': self._wpe_version,
            'wpe_platform': self._wpe_platform,
            'atspi_available': self._atspi_available,
            'gpu_accel': False,
            'packages': pkgs,
            'window_id': self._window_id,
            'cdp_enabled': False,
        }

    async def navigate(self, url: str) -> dict[str, Any]:
        prod = _is_production_wpe_mode(production=self._production, require_real_backend=self._require_real_backend)
        if prod:
            cmd = (
                f'if [ -x {shlex.quote(self.rootfs_path + self.probe_bin)} ]; then '
                f'sudo chroot {shlex.quote(self.rootfs_path)} {shlex.quote(self.probe_bin)} --url {shlex.quote(url)}; '
                'else echo "__MIMI_WPE_PROBE_MISSING__"; exit 127; fi'
            )
        else:
            cmd = (
                f'if [ -x {shlex.quote(self.rootfs_path + self.probe_bin)} ]; then '
                f'sudo chroot {shlex.quote(self.rootfs_path)} {shlex.quote(self.probe_bin)} --url {shlex.quote(url)}; '
                'else echo "{}"; fi'
            )
        proc = await asyncio.to_thread(self._guest_exec, cmd, timeout=25.0)
        if prod and '__MIMI_WPE_PROBE_MISSING__' in (proc.stdout or ''):
            raise RuntimeError('backend_unavailable_fail_closed')
        if proc.returncode != 0:
            raise EnvironmentTransportError(503, 'WPE_NAVIGATE_FAILED', proc.stderr.strip() or 'guest navigate failed')
        payload = json.loads((proc.stdout or '{}').strip() or '{}')
        self._url = str(payload.get('url') or url)
        self._title = str(payload.get('title') or self._title)
        self._last_elements = list(payload.get('elements') or [])
        self._window_id += 1
        png_path = payload.get('screenshot_path')
        if isinstance(png_path, str) and png_path:
            read_proc = await asyncio.to_thread(
                self._guest_exec,
                f'sudo base64 -w0 {shlex.quote(self.rootfs_path + png_path)} 2>/dev/null || true',
                timeout=10.0,
            )
            if read_proc.stdout.strip():
                import base64
                self._last_png = base64.b64decode(read_proc.stdout.strip())
        return {'url': self._url, 'title': self._title, 'window_id': self._window_id}

    async def screenshot(self) -> bytes:
        return self._last_png

    async def observe_tree(self) -> dict[str, Any]:
        return {
            'url': self._url,
            'title': self._title,
            'atspi_available': self._atspi_available,
            'elements': deepcopy(self._last_elements),
        }

    async def _run_input_action(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        acknowledgement_fields = {
            'click': ('clicked',), 'key': ('key',),
            'type_text': ('typed_len',), 'scroll': ('dx', 'dy'),
        }
        if action not in acknowledgement_fields:
            raise RuntimeError('backend_unavailable_fail_closed')
        expected = {field: deepcopy(payload[field]) for field in acknowledgement_fields[action]}
        if self._input_runner is not None:
            res = self._input_runner(action, deepcopy(payload))
            if asyncio.iscoroutine(res) or hasattr(res, '__await__'):
                res = await res
            if not isinstance(res, Mapping):
                raise RuntimeError('backend_unavailable_fail_closed')
            if res.get('ok', True) is not True or res.get('status', 'CONFIRMED') != 'CONFIRMED' or res.get('error'):
                raise RuntimeError('wpe_input_unconfirmed')
            if any(field not in res or type(res[field]) is not type(value) or res[field] != value
                   for field, value in expected.items()):
                raise RuntimeError('wpe_input_unconfirmed')
            result = dict(res)
            if action == 'type_text':
                result.pop('text', None)
            return result
        if _is_production_wpe_mode(production=self._production, require_real_backend=self._require_real_backend):
            raise RuntimeError('backend_unavailable_fail_closed')
        return expected

    async def move(self, x: float, y: float) -> dict[str, Any]:
        return await self._run_input_action('move', {'moved': [x, y]})

    async def mouse_down(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        return await self._run_input_action('mouse_down', {'down': [x, y], 'button': button})

    async def mouse_up(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        return await self._run_input_action('mouse_up', {'up': [x, y], 'button': button})

    async def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict[str, Any]:
        return await self._run_input_action('drag', {'from': [x1, y1], 'to': [x2, y2]})

    async def click(self, x: float, y: float) -> dict[str, Any]:
        return await self._run_input_action('click', {'clicked': [x, y]})

    async def key(self, key: str) -> dict[str, Any]:
        return await self._run_input_action('key', {'key': key})

    async def type_text(self, text: str) -> dict[str, Any]:
        return await self._run_input_action('type_text', {'text': text, 'typed_len': len(text)})

    async def scroll(self, dx: int, dy: int) -> dict[str, Any]:
        return await self._run_input_action('scroll', {'dx': dx, 'dy': dy})

    async def current_url(self) -> str:
        return self._url

    async def window_info(self) -> dict[str, Any]:
        return {
            'window_id': self._window_id,
            'title': self._title,
            'url': self._url,
            'viewport': dict(self._viewport),
            'wpe_platform': self._wpe_platform,
        }

    async def close(self) -> None:
        return None


class WPEBrowserTransport:
    """Native WPE WebKit 2.54.x transport (forbids CDP shims and silent host fallback)."""

    def __init__(
        self,
        *,
        backend: WPEBackendProtocol | None = None,
        wpe_platform: str = 'wayland',
        fetch_download_fn: Callable[..., Awaitable[bytes] | bytes] | None = None,
        production: bool | None = None,
        require_real_backend: bool = False,
    ) -> None:
        if wpe_platform not in SUPPORTED_WPE_PLATFORMS:
            raise ValueError(f'unsupported wpe_platform: {wpe_platform!r}')
        if _is_production_wpe_mode(production=production, require_real_backend=require_real_backend):
            if backend is None or isinstance(backend, InMemoryWPEBackend):
                raise RuntimeError('backend_unavailable_fail_closed')
        self.wpe_platform = wpe_platform
        self._backend = backend or InMemoryWPEBackend(wpe_platform=wpe_platform)
        self._fetch_download_fn = fetch_download_fn
        self._prepared_instances: dict[str, dict[str, Any]] = {}

    async def prepare_browser(
        self,
        environment: BrowserEnvironmentBinding,
        *,
        session_id: str,
        profile_dir: str | Path | None = None,
        headless: bool = True,
        cdp_url: str | None = None,
        viewport: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        if cdp_url:
            raise EnvironmentTransportError(
                400,
                'CDP_SHIM_FORBIDDEN',
                'WPE native transport forbids Chromium/CDP proxy shims',
            )
        validated = validate_environment_binding(
            environment,
            expected_session_id=session_id,
            require_browser=True,
            require_ready=True,
        )
        if validated.kind == 'sandbox' and validated.provider == 'mts1':
            raise EnvironmentTransportError(
                400,
                'ENVIRONMENT_CAPABILITY_MISSING',
                'MTS-1 sandbox cannot run WPE browser',
            )
        vp = dict(viewport or {'width': 1280, 'height': 800})
        platform_mode = 'headless' if headless and self.wpe_platform == 'headless' else self.wpe_platform
        prep = await self._backend.prepare(
            environment=validated,
            session_id=session_id,
            profile_dir=str(profile_dir) if profile_dir is not None else None,
            viewport=vp,
            wpe_platform=platform_mode,
        )
        if prep.get('cdp_url') or prep.get('cdp_enabled') is True:
            raise EnvironmentTransportError(
                400,
                'CDP_SHIM_FORBIDDEN',
                'WPE backend reported forbidden CDP endpoint',
            )
        instance_ref = f'wpe:{validated.environment_id}:{session_id}'
        record = {
            'instance_ref': instance_ref,
            'engine_family': WPE_ENGINE_FAMILY,
            'wpe_version': str(prep.get('wpe_version') or '2.54.3'),
            'wpe_platform': str(prep.get('wpe_platform') or platform_mode),
            'atspi_available': bool(prep.get('atspi_available', True)),
            'gpu_accel': bool(prep.get('gpu_accel', False)),
            'cdp_enabled': False,
            'window_id': prep.get('window_id', 101),
            'environment_id': validated.environment_id,
            'session_id': session_id,
        }
        self._prepared_instances[instance_ref] = record
        return dict(record)

    async def transfer_download(
        self,
        environment: BrowserEnvironmentBinding,
        *,
        remote_path: str,
        filename: str,
        source_origin: str = 'about:blank',
    ) -> dict[str, Any]:
        if self._fetch_download_fn is not None:
            data = self._fetch_download_fn(
                environment=environment,
                remote_path=remote_path,
                filename=filename,
            )
            if asyncio.iscoroutine(data) or hasattr(data, '__await__'):
                data = await data
            if not isinstance(data, (bytes, bytearray)):
                raise EnvironmentTransportError(503, 'VM_DOWNLOAD_TRANSFER_FAILED', 'invalid download bytes')
            raw = bytes(data)
        else:
            candidate = Path(remote_path).resolve()
            if not candidate.is_file():
                raise EnvironmentTransportError(503, 'VM_DOWNLOAD_TRANSFER_FAILED', f'missing download: {remote_path}')
            raw = candidate.read_bytes()
        return write_verified_handoff_file(
            environment.handoff_dir,
            filename,
            raw,
            environment_id=environment.environment_id,
            node_id=environment.node_id,
            session_id=environment.session_id,
            source_origin=source_origin,
            transport_mode='wpe_native',
        )

    async def close_browser(
        self,
        environment: BrowserEnvironmentBinding,
        instance_ref: str | None = None,
    ) -> None:
        if instance_ref:
            self._prepared_instances.pop(instance_ref, None)
        await self._backend.close()


class WPENativeDriver:
    """Native WPE WebKit 2.54.x driver with generation fencing, readback, and zero CDP."""

    engine_family = WPE_ENGINE_FAMILY

    def __init__(
        self,
        *,
        environment: BrowserEnvironmentBinding | dict[str, Any] | None = None,
        transport: WPEBrowserTransport | None = None,
        backend: WPEBackendProtocol | None = None,
        session_id: str | None = None,
        profile_dir: str | Path | None = None,
        downloads_dir: str | Path | None = None,
        viewport: dict[str, int] | None = None,
        wpe_platform: str = 'wayland',
        cdp_url: str | None = None,
        production: bool | None = None,
        require_real_backend: bool = False,
    ) -> None:
        if cdp_url:
            raise EnvironmentTransportError(
                400,
                'CDP_SHIM_FORBIDDEN',
                'WPENativeDriver forbids Chromium/CDP shims',
            )
        if _is_production_wpe_mode(production=production, require_real_backend=require_real_backend):
            if transport is not None:
                if isinstance(getattr(transport, '_backend', None), InMemoryWPEBackend):
                    raise RuntimeError('backend_unavailable_fail_closed')
            elif backend is None or isinstance(backend, InMemoryWPEBackend):
                raise RuntimeError('backend_unavailable_fail_closed')
        self.environment: BrowserEnvironmentBinding | None = None
        if environment is not None:
            self.environment = validate_environment_binding(
                environment,
                expected_session_id=session_id,
                require_browser=True,
                require_ready=True,
            )
        self.session_id = session_id or (self.environment.session_id if self.environment else 'wpe-session')
        self.profile_dir = str(Path(profile_dir).resolve()) if profile_dir is not None else None
        if downloads_dir is not None:
            self.downloads_dir: str | None = str(Path(downloads_dir).resolve())
        elif self.environment is not None:
            self.downloads_dir = self.environment.handoff_dir
        else:
            self.downloads_dir = None
        self.viewport = dict(viewport or {'width': 1280, 'height': 800})
        self._transport = transport or WPEBrowserTransport(
            backend=backend,
            wpe_platform=wpe_platform,
            production=production,
            require_real_backend=require_real_backend,
        )
        self._backend = self._transport._backend
        self._prepared: dict[str, Any] | None = None
        self._instance_ref: str | None = None
        self._closed = False
        self._closing = False
        self._unknown = False
        self._scene_generation = 1
        self._window_generation = 1
        self._last_snapshot: PerceptionSnapshot | None = None
        self._navigation_url: str | None = None
        self._downloads: list[dict[str, Any]] = []
        self._cdp_url = None
        self._pointer = PointerTelemetryTracker(
            x=float(self.viewport.get('width', 1280)) / 2.0,
            y=float(self.viewport.get('height', 800)) / 2.0,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    @property
    def transport_mode(self) -> str:
        return 'wpe_native_vm' if (self.environment and self.environment.kind == 'vm') else 'wpe_native'

    @property
    def cdp_url(self) -> None:
        return None

    @property
    def scene_generation(self) -> int:
        return self._scene_generation

    @property
    def window_generation(self) -> int:
        return self._window_generation

    @property
    def commit_status(self) -> str:
        if self._closed:
            return 'CLOSED'
        if self._unknown:
            return 'UNKNOWN'
        return 'CONFIRMED'

    def is_ready(self) -> bool:
        return not self._closing and not self._closed and not self._unknown

    def environment_metadata(self) -> dict[str, Any]:
        return {
            'browser_app': 'mimi_browser',
            'engine_family': WPE_ENGINE_FAMILY,
            'wpe_target_series': WPE_TARGET_SERIES,
            'wpe_version': (self._prepared or {}).get('wpe_version', '2.54.3'),
            'wpe_platform': (self._prepared or {}).get('wpe_platform', self._transport.wpe_platform),
            'gpu_accel': (self._prepared or {}).get('gpu_accel', False),
            'cdp_enabled': False,
            'transport_mode': self.transport_mode,
            'environment_id': self.environment.environment_id if self.environment else None,
            'node_id': self.environment.node_id if self.environment else None,
            'session_id': self.session_id,
            'profile_dir': self.profile_dir,
            'downloads_dir': self.downloads_dir,
            'scene_generation': self._scene_generation,
            'window_generation': self._window_generation,
            'commit_status': self.commit_status,
            'ready': self.is_ready(),
        }

    async def start(self, *, headless: bool = True) -> dict[str, Any]:
        if self.environment is not None:
            if self.environment.kind == 'vm' and self._transport is None:
                raise EnvironmentTransportError(
                    503,
                    'VM_TRANSPORT_UNAVAILABLE',
                    'VM environment requires explicit WPE transport; host fallback forbidden',
                )
            self._prepared = await self._transport.prepare_browser(
                self.environment,
                session_id=self.session_id,
                profile_dir=self.profile_dir,
                headless=headless,
                viewport=self.viewport,
            )
            self._instance_ref = self._prepared['instance_ref']
        else:
            self._prepared = await self._backend.prepare(
                environment=None,
                session_id=self.session_id,
                profile_dir=self.profile_dir,
                viewport=self.viewport,
                wpe_platform=self._transport.wpe_platform,
            )
        return dict(self._prepared)

    def _require_confirmed(self) -> None:
        if self._closing or self._closed:
            raise EnvironmentTransportError(410, 'BROWSER_CLOSED', 'WPE browser session closed')
        if self._unknown:
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', 'WPE state is UNKNOWN; reconciliation required')

    async def observe_perception(self, *, include_frame: bool = True) -> PerceptionSnapshot:
        snap = await self._capture_perception(include_frame=include_frame)
        self._last_snapshot = snap
        return snap

    async def _capture_perception(self, *, include_frame: bool) -> PerceptionSnapshot:
        if self._closing or self._closed:
            raise EnvironmentTransportError(410, 'BROWSER_CLOSED', 'WPE browser session closed')
        tree = await self._backend.observe_tree()
        frame = await self._backend.screenshot() if include_frame else b''
        return normalize_atspi_tree(
            tree.get('elements') or (),
            session_id=self.session_id,
            environment_id=self.environment.environment_id if self.environment else None,
            url=str(tree.get('url') or await self._backend.current_url()),
            title=str(tree.get('title') or ''),
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
            frame_bytes=frame if frame else None,
            frame_width=int(self.viewport.get('width', 1280)),
            frame_height=int(self.viewport.get('height', 800)),
            atspi_available=bool(tree.get('atspi_available', True)),
            observation_source=tree.get('observation_source'),
            engine_family=WPE_ENGINE_FAMILY,
        )

    async def reconcile_unknown(self) -> PerceptionSnapshot:
        """Re-read live WPE state to recover from UNKNOWN only after explicit verification."""
        snap = await self._capture_perception(include_frame=True)
        if self._closing or self._closed:
            raise EnvironmentTransportError(410, 'BROWSER_CLOSED', 'WPE browser session closed')
        if snap.frame_sha256 is None:
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', 'WPE recovery frame unavailable')
        self._scene_generation += 1
        snap = replace(snap, scene_generation=self._scene_generation)
        self._pointer.sync_generations(
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
            reset_idle=True,
        )
        self._last_snapshot = snap
        self._unknown = False
        return snap

    async def navigate(self, url: str, *, action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        if not isinstance(url, str) or not url.strip():
            raise ValueError('invalid URL')
        try:
            res = await self._backend.navigate(url)
            readback_url = await self._backend.current_url()
        except Exception as exc:
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'navigation unconfirmed: {exc}') from exc
        accepted = (
            readback_url == url
            or (
                not url.startswith('about:')
                and isinstance(readback_url, str)
                and readback_url not in ('', 'about:blank', '[REDACTED URL]')
                and _is_non_loopback_http_url(readback_url)
            )
        )
        if not accepted:
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(
                503,
                'COMMIT_UNKNOWN',
                f'navigation readback mismatch: expected {url!r}, observed {readback_url!r}',
            )
        self._navigation_url = readback_url
        self._scene_generation += 1
        self._window_generation += 1
        snap_ptr = self._pointer.snapshot()['pointer']
        self._pointer.record(
            'stationary',
            snap_ptr['x'],
            snap_ptr['y'],
            button_down=False,
            drag_origin=None,
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )
        if isinstance(res, Mapping):
            await self.observe_perception(include_frame=True)

    async def screenshot(self) -> bytes:
        self._require_confirmed()
        return await self._backend.screenshot()

    @staticmethod
    def _validate_xy(x: float, y: float) -> tuple[float, float]:
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in (x, y)):
            raise ValueError('invalid coordinates')
        return float(x), float(y)

    @staticmethod
    def _check_input_ack(result):
        if isinstance(result, Mapping) and (
            result.get('confirmed', True) is not True or result.get('ok', True) is not True
            or result.get('status', 'CONFIRMED') != 'CONFIRMED' or result.get('error')
        ):
            raise RuntimeError('input unconfirmed')

    @classmethod
    def _executed_xy(cls, result, x, y):
        cls._check_input_ack(result)
        if isinstance(result, Mapping) and 'executed_xy' in result:
            return cls._validate_xy(*result['executed_xy'])
        return x, y

    async def move(self, x: float, y: float, *, action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        nx, ny = self._validate_xy(x, y)
        try:
            mover = getattr(self._backend, 'move', None)
            if not callable(mover):
                raise RuntimeError('move backend unavailable')
            nx, ny = self._executed_xy(await mover(nx, ny), nx, ny)
        except Exception as exc:
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'move unconfirmed: {exc}') from exc
        self._scene_generation += 1
        self._pointer.record(
            'drag_move' if self._pointer.button_down else 'move',
            nx,
            ny,
            button_down=self._pointer.button_down,
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def mouse_down(self, x: float, y: float, *, button: str = 'left', action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        nx, ny = self._validate_xy(x, y)
        try:
            down_fn = getattr(self._backend, 'mouse_down', None)
            if not callable(down_fn):
                raise RuntimeError('mouse_down backend unavailable')
            nx, ny = self._executed_xy(await down_fn(nx, ny, button=button), nx, ny)
        except Exception as exc:
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'mouse_down unconfirmed: {exc}') from exc
        self._scene_generation += 1
        self._pointer.record(
            'drag_start',
            nx,
            ny,
            button_down=True,
            drag_origin={'x': nx, 'y': ny},
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def mouse_up(self, x: float, y: float, *, button: str = 'left', action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        nx, ny = self._validate_xy(x, y)
        try:
            up_fn = getattr(self._backend, 'mouse_up', None)
            if not callable(up_fn):
                raise RuntimeError('mouse_up backend unavailable')
            nx, ny = self._executed_xy(await up_fn(nx, ny, button=button), nx, ny)
        except Exception as exc:
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'mouse_up unconfirmed: {exc}') from exc
        self._scene_generation += 1
        self._pointer.record(
            'drag_end',
            nx,
            ny,
            button_down=False,
            drag_origin=None,
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def drag(self, x1: float, y1: float, x2: float, y2: float, *, action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        sx, sy = self._validate_xy(x1, y1)
        ex, ey = self._validate_xy(x2, y2)
        drag_fn = getattr(self._backend, 'drag', None)
        try:
            if callable(drag_fn):
                result = await drag_fn(sx, sy, ex, ey)
                self._check_input_ack(result)
                if isinstance(result, Mapping) and 'executed_start' in result:
                    sx, sy = self._validate_xy(*result['executed_start'])
                    ex, ey = self._validate_xy(*result['executed_end'])
                origin = {'x': sx, 'y': sy}
                # A single native RPC acknowledges both endpoints on the host clock.
                # WebDriver does not report intermediate motion or per-step times.
                self._scene_generation += 1
                acknowledged_ms = time.monotonic_ns() / 1_000_000.0
                self._pointer.record(
                    'drag_start', sx, sy, button_down=True, drag_origin=origin,
                    action_id=action_id, scene_generation=self._scene_generation,
                    monotonic_ms=acknowledged_ms,
                )
            else:
                down_fn = self._backend.mouse_down
                move_fn = self._backend.move
                up_fn = self._backend.mouse_up
                requested_start = (sx, sy)
                sx, sy = self._executed_xy(await down_fn(sx, sy), sx, sy)
                origin = {'x': sx, 'y': sy}
                self._pointer.record(
                    'drag_start', sx, sy, button_down=True, drag_origin=origin, action_id=action_id,
                )
                for x, y in (((requested_start[0] + ex) / 2, (requested_start[1] + ey) / 2), (ex, ey)):
                    x, y = self._executed_xy(await move_fn(x, y), x, y)
                    self._pointer.record('drag_move', x, y, action_id=action_id)
                ex, ey = self._executed_xy(await up_fn(ex, ey), ex, ey)
                self._scene_generation += 1
                acknowledged_ms = time.monotonic_ns() / 1_000_000.0
        except Exception as exc:
            self._unknown = True
            self._pointer.mark_paused(action_id=action_id, source_kind='unconfirmed_execution')
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'drag unconfirmed: {exc}') from exc
        self._pointer.record(
            'drag_end', ex, ey, button_down=False, drag_origin=origin,
            action_id=action_id, scene_generation=self._scene_generation,
            monotonic_ms=acknowledged_ms,
        )

    async def click(self, x: float, y: float, *, action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        nx, ny = self._validate_xy(x, y)
        try:
            nx, ny = self._executed_xy(await self._backend.click(nx, ny), nx, ny)
        except Exception as exc:
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'click unconfirmed: {exc}') from exc
        self._scene_generation += 1
        self._pointer.record(
            'click',
            nx,
            ny,
            button_down=False,
            drag_origin=None,
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    @property
    def pointer_tracker(self) -> PointerTelemetryTracker:
        return self._pointer

    def mark_pointer_stationary(self, *, action_id=None) -> dict[str, Any]:
        return self._pointer.mark_stationary(
            action_id=action_id or 'act_' + uuid.uuid4().hex,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    def pointer_state(self) -> dict[str, Any]:
        return self._pointer.snapshot()

    async def key(self, key: str, *, action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        if not isinstance(key, str) or not key or len(key) > 128 or '\x00' in key:
            raise ValueError('invalid key')
        try:
            key_actions(key)
        except InputRejected:
            raise EnvironmentTransportError(400, 'WPE_OPERATION_UNSUPPORTED', 'unsupported key') from None
        try:
            self._check_input_ack(await self._backend.key(key))
        except Exception as exc:
            if (isinstance(exc, EnvironmentTransportError) and exc.status == 400
                    and exc.code == 'WPE_OPERATION_UNSUPPORTED'):
                # Explicit pre-I/O rejection; execution errors use UNKNOWN.
                raise
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'key unconfirmed: {exc}') from exc
        self._scene_generation += 1
        snap_ptr = self._pointer.snapshot()['pointer']
        self._pointer.record(
            'stationary',
            snap_ptr['x'],
            snap_ptr['y'],
            button_down=False,
            drag_origin=None,
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def type_text(self, text: str, *, action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        if not isinstance(text, str) or '\x00' in text or len(text) > 100_000:
            raise ValueError('invalid text')
        try:
            self._check_input_ack(await self._backend.type_text(text))
        except Exception as exc:
            if (isinstance(exc, EnvironmentTransportError) and exc.status == 400
                    and exc.code == 'WPE_OPERATION_UNSUPPORTED'):
                raise
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'type unconfirmed: {exc}') from exc
        self._scene_generation += 1
        snap_ptr = self._pointer.snapshot()['pointer']
        self._pointer.record(
            'stationary',
            snap_ptr['x'],
            snap_ptr['y'],
            button_down=False,
            drag_origin=None,
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def scroll(self, dx: int, dy: int, *, action_id: str | None = None) -> None:
        self._require_confirmed()
        action_id = action_id or 'act_' + uuid.uuid4().hex
        if type(dx) is not int or type(dy) is not int or abs(dx) > 1_000_000 or abs(dy) > 1_000_000:
            raise ValueError('invalid scroll delta')
        try:
            self._check_input_ack(await self._backend.scroll(dx, dy))
        except Exception as exc:
            if (isinstance(exc, EnvironmentTransportError) and exc.status == 400
                    and exc.code == 'WPE_OPERATION_UNSUPPORTED'):
                raise
            self._unknown = True
            self._pointer.mark_paused(
                reason_state='paused',
                action_id=action_id,
                source_kind='unconfirmed_execution',
                scene_generation=self._scene_generation,
                window_generation=self._window_generation,
            )
            raise EnvironmentTransportError(503, 'COMMIT_UNKNOWN', f'scroll unconfirmed: {exc}') from exc
        self._scene_generation += 1
        snap_ptr = self._pointer.snapshot()['pointer']
        self._pointer.record(
            'stationary',
            snap_ptr['x'],
            snap_ptr['y'],
            button_down=False,
            drag_origin=None,
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def current_url(self) -> str:
        self._require_confirmed()
        return await self._backend.current_url()

    async def window_info(self) -> dict[str, Any]:
        self._require_confirmed()
        info = await self._backend.window_info()
        info['scene_generation'] = self._scene_generation
        info['window_generation'] = self._window_generation
        info['engine_family'] = WPE_ENGINE_FAMILY
        return info

    async def save_download_bytes(
        self,
        filename: str,
        data: bytes,
        *,
        source_origin: str = 'about:blank',
        mime_type: str = 'application/octet-stream',
    ) -> dict[str, Any]:
        self._require_confirmed()
        target_dir = self.environment.handoff_dir if self.environment else self.downloads_dir
        if not target_dir:
            raise EnvironmentTransportError(400, 'HANDOFF_DIR_UNCONFIGURED', 'no handoff_dir configured')
        rec = write_verified_handoff_file(
            target_dir,
            filename,
            data,
            environment_id=self.environment.environment_id if self.environment else None,
            node_id=self.environment.node_id if self.environment else None,
            session_id=self.session_id,
            source_origin=source_origin,
            transport_mode=self.transport_mode,
            mime_type=mime_type,
        )
        self._downloads.append(deepcopy(rec))
        return rec

    def list_downloads(self) -> list[dict[str, Any]]:
        return deepcopy(self._downloads)

    async def close(self) -> None:
        if self._closed:
            return
        self._closing = True
        action_id = 'close_' + uuid.uuid4().hex
        self._pointer.mark_paused(
            reason_state='disconnected',
            action_id=action_id,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )
        try:
            if self.environment is not None:
                await self._transport.close_browser(self.environment, self._instance_ref)
            else:
                await self._backend.close()
            self._pointer.mark_paused(
                reason_state='disconnected', action_id=action_id, confirmed=True,
                source_kind='observed_execution',
            )
        finally:
            self._closed = True
