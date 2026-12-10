"""Isolated WPE WebKit browser engine port. Session authorization belongs to the caller.

The caller must fence ownership and generation with each effect; this engine
alone does not implement C-B authority or make takeover atomic.

VNext18 convergence:
- WPE WebKit 2.54.x (`WPENativeDriver`) is the sole official Agent Browser runtime.
- Legacy EgoLite, Chromium, Playwright, and CDP proxy shims are retired (fail-closed).
- Preserves explicit Seam-4 environment_id binding and verified download handoffs.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import time
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol
from urllib.parse import urlsplit

MIMI_BROWSER_APP = 'mimi_browser'
ENGINE_FAMILY_WPE = 'wpe-webkit'
OFFICIAL_BROWSER_ENGINE_FAMILY = ENGINE_FAMILY_WPE
RETIRED_ENGINE_FAMILIES = frozenset({
    'ego-lite',
    'chromium',
    'firefox',
    'chrome',
    'playwright',
})
WPE_EXECUTABLE_CANDIDATES = ('WPEWebDriver', 'MiniBrowser', 'cog', 'wpewebkit-webdriver')

VALID_ENV_KINDS = frozenset({'host', 'vm', 'sandbox'})
VALID_ENV_LIFECYCLE = frozenset({
    'creating', 'ready', 'running', 'stopping', 'stopped', 'destroyed', 'error',
})
READY_ENV_STATES = frozenset({'ready', 'running'})

_SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9._-]+')


def _is_nonempty_executable(path: str | Path | None) -> bool:
    if not path:
        return False
    try:
        candidate = Path(path)
        return candidate.is_file() and candidate.stat().st_size > 0 and os.access(candidate, os.X_OK)
    except OSError:
        return False


def discover_executable() -> str | None:
    """Discover the official WPE WebKit runtime executable (never legacy browsers)."""
    wpe_override = os.environ.get('MIMI_WPE_EXECUTABLE')
    if wpe_override and _is_nonempty_executable(wpe_override):
        return wpe_override
    for name in WPE_EXECUTABLE_CANDIDATES:
        found = shutil.which(name)
        if found and _is_nonempty_executable(found):
            return found
    return None


class EnvironmentTransportError(RuntimeError):
    """Typed Seam-4 environment/transport failure (never falls back silently to host)."""

    def __init__(self, status: int, code: str, message: str | None = None):
        self.status = int(status)
        self.code = str(code)
        super().__init__(message or code)


def _valid_text(value: Any, *, max_len: int = 256) -> bool:
    return (
        type(value) is str
        and bool(value)
        and value == value.strip()
        and len(value) <= max_len
        and '\x00' not in value
    )


def _safe_origin(url: str | None) -> str:
    if not isinstance(url, str) or not url.strip():
        return 'about:blank'
    try:
        parsed = urlsplit(url.strip())
    except ValueError:
        return 'unknown-origin'
    scheme = (parsed.scheme or '').lower()
    if scheme == 'file':
        return 'file://local'
    if scheme == 'about':
        return 'about:blank'
    if scheme in ('http', 'https') and parsed.hostname:
        host = f'[{parsed.hostname}]' if ':' in parsed.hostname else parsed.hostname.lower()
        try:
            port = parsed.port
        except ValueError:
            return 'unknown-origin'
        return f'{scheme}://{host}:{port}' if port is not None else f'{scheme}://{host}'
    return 'unknown-origin'


@dataclass(frozen=True)
class BrowserEnvironmentBinding:
    """Seam-4 unified execution environment descriptor consumed by Mimi Browser runtime."""

    environment_id: str
    node_id: str
    session_id: str
    lease_id: str
    kind: str
    provider: str
    os: str
    arch: str
    capabilities: tuple[str, ...]
    lifecycle_state: str
    workspace_root: str
    handoff_dir: str

    def to_dict(self) -> dict[str, Any]:
        return {
            'environment_id': self.environment_id,
            'node_id': self.node_id,
            'session_id': self.session_id,
            'lease_id': self.lease_id,
            'kind': self.kind,
            'provider': self.provider,
            'os': self.os,
            'arch': self.arch,
            'capabilities': list(self.capabilities),
            'lifecycle_state': self.lifecycle_state,
            'workspace_root': self.workspace_root,
            'handoff_dir': self.handoff_dir,
        }


def validate_environment_binding(
    env: BrowserEnvironmentBinding | dict[str, Any] | None,
    *,
    expected_environment_id: str | None = None,
    expected_session_id: str | None = None,
    require_browser: bool = True,
    require_ready: bool = True,
) -> BrowserEnvironmentBinding:
    """Validate Seam-4 environment identity and fail closed on mismatch or missing capability."""
    if isinstance(env, BrowserEnvironmentBinding):
        raw = env.to_dict()
    elif isinstance(env, dict):
        raw = env
    else:
        raise EnvironmentTransportError(400, 'ENVIRONMENT_REQUIRED', 'explicit environment binding required')

    required_str = (
        'environment_id', 'node_id', 'session_id', 'lease_id',
        'kind', 'provider', 'os', 'arch', 'lifecycle_state',
        'workspace_root', 'handoff_dir',
    )
    for field in required_str:
        if not _valid_text(raw.get(field), max_len=1024):
            raise EnvironmentTransportError(400, 'ENVIRONMENT_INVALID', f'invalid environment field: {field}')

    kind = raw['kind']
    if kind not in VALID_ENV_KINDS:
        raise EnvironmentTransportError(400, 'ENVIRONMENT_INVALID', f'unsupported environment kind: {kind}')

    lifecycle_state = raw['lifecycle_state']
    if lifecycle_state not in VALID_ENV_LIFECYCLE:
        raise EnvironmentTransportError(400, 'ENVIRONMENT_INVALID', f'unsupported lifecycle_state: {lifecycle_state}')

    caps_raw = raw.get('capabilities')
    if not isinstance(caps_raw, (list, tuple)) or any(not _valid_text(c, max_len=64) for c in caps_raw):
        raise EnvironmentTransportError(400, 'ENVIRONMENT_INVALID', 'invalid capabilities list')
    capabilities = tuple(dict.fromkeys(caps_raw))

    if not os.path.isabs(raw['workspace_root']) or not os.path.isabs(raw['handoff_dir']):
        raise EnvironmentTransportError(400, 'ENVIRONMENT_INVALID', 'workspace_root and handoff_dir must be absolute')

    if expected_environment_id is not None and raw['environment_id'] != expected_environment_id:
        raise EnvironmentTransportError(
            409,
            'ENVIRONMENT_MISMATCH',
            f'requested environment_id {expected_environment_id} does not match bound {raw["environment_id"]}',
        )
    if expected_session_id is not None and raw['session_id'] != expected_session_id:
        raise EnvironmentTransportError(
            409,
            'ENVIRONMENT_MISMATCH',
            f'environment bound to session {raw["session_id"]}, not {expected_session_id}',
        )

    if require_browser and 'browser' not in capabilities:
        raise EnvironmentTransportError(
            400,
            'ENVIRONMENT_CAPABILITY_MISSING',
            f'environment {raw["environment_id"]} ({kind}/{raw["provider"]}) lacks browser capability; host fallback forbidden',
        )
    if require_ready and lifecycle_state not in READY_ENV_STATES:
        raise EnvironmentTransportError(
            503,
            'ENVIRONMENT_NOT_READY',
            f'environment {raw["environment_id"]} is {lifecycle_state}, not ready/running',
        )

    return BrowserEnvironmentBinding(
        environment_id=raw['environment_id'],
        node_id=raw['node_id'],
        session_id=raw['session_id'],
        lease_id=raw['lease_id'],
        kind=kind,
        provider=raw['provider'],
        os=raw['os'],
        arch=raw['arch'],
        capabilities=capabilities,
        lifecycle_state=lifecycle_state,
        workspace_root=raw['workspace_root'],
        handoff_dir=raw['handoff_dir'],
    )


def sanitize_download_filename(name: str) -> str:
    """Sanitize a browser-supplied filename so it can never escape handoff_dir."""
    if not isinstance(name, str) or not name.strip():
        return 'download.bin'
    base = Path(name.replace('\\', '/')).name.strip()
    if base in ('', '.', '..'):
        return 'download.bin'
    cleaned = _SAFE_FILENAME_RE.sub('_', base).lstrip('.')
    if not cleaned:
        return 'download.bin'
    return cleaned[:180]


def write_verified_handoff_file(
    handoff_dir: str | Path,
    filename: str,
    data: bytes,
    *,
    environment_id: str | None = None,
    node_id: str | None = None,
    session_id: str | None = None,
    source_origin: str = 'about:blank',
    transport_mode: str = 'local',
    mime_type: str = 'application/octet-stream',
) -> dict[str, Any]:
    """Atomically write bytes into handoff_dir and return a verified Seam-4/Artifact receipt."""
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError('download data must be bytes')
    raw = bytes(data)
    root = Path(handoff_dir).resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    safe_name = sanitize_download_filename(filename)
    stem = Path(safe_name).stem or 'download'
    suffix = Path(safe_name).suffix
    dest = root / safe_name
    counter = 1
    while dest.exists():
        dest = root / f'{stem}_{counter}{suffix}'
        counter += 1
    resolved_dest = dest.resolve()
    if resolved_dest.parent != root:
        raise ValueError('download path escaped handoff_dir')

    tmp = root / f'.{dest.name}.{os.getpid()}.{time.time_ns()}.tmp'
    with open(tmp, 'wb') as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, resolved_dest)
    digest = hashlib.sha256(raw).hexdigest()
    return {
        'filename': resolved_dest.name,
        'path': str(resolved_dest),
        'handoff_dir': str(root),
        'size_bytes': len(raw),
        'sha256': digest,
        'mime_type': mime_type,
        'environment_id': environment_id,
        'node_id': node_id,
        'session_id': session_id,
        'source_origin': _safe_origin(source_origin),
        'transport': transport_mode,
        'created_at': time.time(),
    }


class BrowserEngine:
    """WPE-only browser engine facade delegating to WPENativeDriver."""

    def __init__(
        self,
        driver: Any = None,
        *,
        backend: Any = None,
        user_data_dir: str | Path | None = None,
        downloads_dir: str | Path | None = None,
        environment: BrowserEnvironmentBinding | dict[str, Any] | None = None,
        session_id: str | None = None,
        headless: bool = True,
        viewport: dict[str, int] | None = None,
        wpe_platform: str = 'wayland',
    ):
        if driver is None and backend is not None:
            from .wpe_driver import WPENativeDriver
            driver = WPENativeDriver(
                environment=environment,
                backend=backend,
                session_id=session_id,
                profile_dir=user_data_dir,
                downloads_dir=downloads_dir,
                viewport=viewport,
                wpe_platform=wpe_platform,
            )
        self._driver = driver
        self._closed = False
        self._closing = False
        self._close_lock = asyncio.Lock()
        self._close_error: BaseException | None = None
        self.headless = bool(headless)

    @property
    def cdp_url(self) -> None:
        return None

    @property
    def scene_generation(self) -> int:
        return getattr(self._driver, 'scene_generation', 1)

    @property
    def window_generation(self) -> int:
        return getattr(self._driver, 'window_generation', 1)

    @property
    def environment(self) -> BrowserEnvironmentBinding | None:
        return getattr(self._driver, 'environment', None)

    @environment.setter
    def environment(self, value: BrowserEnvironmentBinding | None) -> None:
        if self._driver is not None:
            self._driver.environment = value

    @property
    def downloads_dir(self) -> str | None:
        return getattr(self._driver, 'downloads_dir', None)

    @downloads_dir.setter
    def downloads_dir(self, value: str | None) -> None:
        if self._driver is not None:
            self._driver.downloads_dir = value

    @property
    def environment_id(self) -> str | None:
        env = self.environment
        return env.environment_id if env is not None else None

    @property
    def node_id(self) -> str | None:
        env = self.environment
        return env.node_id if env is not None else None

    @property
    def session_id(self) -> str | None:
        return getattr(self._driver, 'session_id', None)

    @property
    def user_data_dir(self) -> str | None:
        return getattr(self._driver, 'profile_dir', None)

    @property
    def transport_mode(self) -> str:
        return getattr(self._driver, 'transport_mode', 'wpe_native')

    @property
    def commit_status(self) -> str:
        if self._closed or self._closing:
            return 'CLOSED'
        return getattr(self._driver, 'commit_status', 'CLOSED' if self._driver is None else 'CONFIRMED')

    def environment_metadata(self) -> dict[str, Any]:
        if self._driver is not None and callable(getattr(self._driver, 'environment_metadata', None)):
            meta = dict(self._driver.environment_metadata())
            meta.setdefault('browser_app', MIMI_BROWSER_APP)
            return meta
        return {
            'browser_app': MIMI_BROWSER_APP,
            'engine_family': ENGINE_FAMILY_WPE,
            'transport_mode': self.transport_mode,
            'environment_id': self.environment_id,
            'node_id': self.node_id,
            'session_id': self.session_id,
            'user_data_dir': self.user_data_dir,
            'downloads_dir': self.downloads_dir,
            'headless': self.headless,
            'persistent_profile': self.user_data_dir is not None,
            'cdp_enabled': False,
            'ready': self.is_ready(),
        }

    @classmethod
    async def launch(
        cls,
        executable=None,
        args=None,
        *,
        user_data_dir: str | Path | None = None,
        downloads_path: str | Path | None = None,
        headless: bool = True,
        viewport: dict[str, int] | None = None,
        locale: str = 'en-US',
        cdp_url: str | None = None,
        environment: BrowserEnvironmentBinding | dict[str, Any] | None = None,
        transport: Any = None,
        session_id: str | None = None,
        accept_downloads: bool = True,
        engine_family: str | None = None,
        wpe_platform: str = 'wayland',
        wpe_backend: Any = None,
    ):
        """Launch Mimi Browser (WPE WebKit 2.54.x native), failing closed on retired engines."""
        from .wpe_driver import WPEBrowserTransport, WPENativeDriver

        normalized_family = (
            engine_family.strip().lower()
            if isinstance(engine_family, str) and engine_family.strip()
            else engine_family
        )

        if normalized_family == ENGINE_FAMILY_WPE or (
            normalized_family is None and isinstance(transport, WPEBrowserTransport)
        ):
            if cdp_url:
                raise EnvironmentTransportError(
                    400,
                    'CDP_SHIM_FORBIDDEN',
                    'WPE WebKit native launch forbids Chromium/CDP proxy shims',
                )
            if transport is not None and not isinstance(transport, WPEBrowserTransport):
                raise EnvironmentTransportError(
                    410,
                    'LEGACY_BROWSER_ENGINE_RETIRED',
                    f'Legacy browser transport {type(transport).__name__} is retired; only WPEBrowserTransport is supported',
                )
            wpe_driver = WPENativeDriver(
                environment=environment,
                transport=transport if isinstance(transport, WPEBrowserTransport) else None,
                backend=wpe_backend,
                session_id=session_id,
                profile_dir=user_data_dir,
                downloads_dir=downloads_path,
                viewport=viewport,
                wpe_platform=wpe_platform,
            )
            await wpe_driver.start(headless=headless)
            return wpe_driver

        requested = normalized_family or ('cdp' if cdp_url else 'unspecified')
        raise EnvironmentTransportError(
            410,
            'LEGACY_BROWSER_ENGINE_RETIRED',
            f'Legacy browser engine ({requested}) is retired; only {ENGINE_FAMILY_WPE!r} is supported',
        )

    @classmethod
    async def connect_over_cdp(cls, cdp_url: str, **_kwargs):
        """Always forbid CDP shims in WPE-only BrowserEngine."""
        raise EnvironmentTransportError(
            400,
            'CDP_SHIM_FORBIDDEN',
            'CDP proxy shims are forbidden; only native WPE WebKit is supported',
        )

    @classmethod
    async def launch_wpe(
        cls,
        *,
        user_data_dir: str | Path | None = None,
        downloads_path: str | Path | None = None,
        headless: bool = True,
        viewport: dict[str, int] | None = None,
        environment: BrowserEnvironmentBinding | dict[str, Any] | None = None,
        transport: Any = None,
        backend: Any = None,
        session_id: str | None = None,
        wpe_platform: str = 'wayland',
    ):
        """Launch native WPE WebKit 2.54.x + WPEPlatform without Chromium or CDP."""
        return await cls.launch(
            user_data_dir=user_data_dir,
            downloads_path=downloads_path,
            headless=headless,
            viewport=viewport,
            environment=environment,
            transport=transport,
            session_id=session_id,
            engine_family=ENGINE_FAMILY_WPE,
            wpe_platform=wpe_platform,
            wpe_backend=backend,
        )

    def is_ready(self) -> bool:
        if self._closing or self._closed or self._driver is None:
            return False
        return bool(self._driver.is_ready())

    def _require_open(self) -> Any:
        if self._closing or self._closed or self._driver is None:
            raise RuntimeError('browser session closed')
        return self._driver

    async def start(self, *, headless: bool = True) -> dict[str, Any]:
        driver = self._require_open()
        return await driver.start(headless=headless)

    async def navigate(self, url: str, *, action_id: str | None = None) -> None:
        driver = self._require_open()
        await driver.navigate(url, action_id=action_id)

    async def screenshot(self) -> bytes:
        driver = self._require_open()
        return await driver.screenshot()

    async def observe_perception(self, *, include_frame: bool = True):
        driver = self._require_open()
        return await driver.observe_perception(include_frame=include_frame)

    async def reconcile_unknown(self):
        driver = self._require_open()
        return await driver.reconcile_unknown()

    async def move(self, x: float, y: float, *, action_id: str | None = None) -> None:
        driver = self._require_open()
        await driver.move(x, y, action_id=action_id)

    async def mouse_down(self, x: float, y: float, *, button: str = 'left', action_id: str | None = None) -> None:
        driver = self._require_open()
        await driver.mouse_down(x, y, button=button, action_id=action_id)

    async def mouse_up(self, x: float, y: float, *, button: str = 'left', action_id: str | None = None) -> None:
        driver = self._require_open()
        await driver.mouse_up(x, y, button=button, action_id=action_id)

    async def drag(self, x1: float, y1: float, x2: float, y2: float, *, action_id: str | None = None) -> None:
        driver = self._require_open()
        await driver.drag(x1, y1, x2, y2, action_id=action_id)

    async def click(self, x: float, y: float, *, action_id: str | None = None) -> None:
        driver = self._require_open()
        await driver.click(x, y, action_id=action_id)

    def mark_pointer_stationary(self) -> dict[str, Any]:
        driver = self._require_open()
        return driver.mark_pointer_stationary()

    def pointer_state(self) -> dict[str, Any]:
        driver = self._require_open()
        return driver.pointer_state()

    async def key(self, key: str, *, action_id: str | None = None) -> None:
        driver = self._require_open()
        await driver.key(key, action_id=action_id)

    async def type_text(self, text: str) -> None:
        driver = self._require_open()
        await driver.type_text(text)

    async def scroll(self, dx: int, dy: int) -> None:
        driver = self._require_open()
        await driver.scroll(dx, dy)

    async def current_url(self) -> str:
        driver = self._require_open()
        return await driver.current_url()

    async def window_info(self) -> dict[str, Any]:
        driver = self._require_open()
        return await driver.window_info()

    async def save_download_bytes(
        self,
        filename: str,
        data: bytes,
        *,
        source_origin: str = 'about:blank',
        mime_type: str = 'application/octet-stream',
    ) -> dict[str, Any]:
        driver = self._require_open()
        return await driver.save_download_bytes(
            filename,
            data,
            source_origin=source_origin,
            mime_type=mime_type,
        )

    def list_downloads(self) -> list[dict[str, Any]]:
        if self._driver is None:
            return []
        return self._driver.list_downloads()

    async def close(self) -> None:
        self._closing = True
        async with self._close_lock:
            if self._closed:
                return
            if self._driver is not None:
                try:
                    await self._driver.close()
                except BaseException as exc:
                    self._close_error = exc
                    raise
            self._closed = True
            self._close_error = None


# The engine and the C-B authority are separate ports. The authority must hold
# its fence until the awaited effect completes, including across all consumers.
class AsyncEnginePort(Protocol):
    async def navigate(self, url: str) -> None: ...
    async def screenshot(self) -> bytes: ...
    async def click(self, x: float, y: float) -> None: ...
    async def key(self, key: str) -> None: ...
    async def close(self) -> None: ...


class AsyncSessionAuthority(Protocol):
    async def execute(self, request: dict, effect: Callable[[], Awaitable[Any]] | None = None) -> tuple[dict, Any]:
        """Atomically validate the current C-B request, await an allowed effect,
        and commit the transition. Denial/stale must not call effect; a failed
        effect must not commit a successful transition. Partial effects have an
        unknown outcome and require reconciliation before retry. All consumers
        must share this same fence.
        """
        ...


class BoundBrowserSession:
    """Bind one engine instance to C-B session identity and trusted authority.

    Validators are the authoritative C-B contract functions, injected by the
    integrator; this module does not create a second contract or authority.
    Callers must use the returned session on the next operation.
    """
    _identity_fields = ('customer_domain', 'identity', 'profile_ref', 'runtime_instance')

    def __init__(self, engine: AsyncEnginePort, authority: AsyncSessionAuthority,
                 session: dict, validate_request: Callable, validate_result: Callable):
        self.engine, self.authority = engine, authority
        self._identity = {k: session[k] for k in self._identity_fields}
        self._validate_request, self._validate_result = validate_request, validate_result

    async def _execute(self, operation, actor, session, effect=None):
        ref = deepcopy(session)
        if any(ref.get(k) != v for k, v in self._identity.items()):
            raise ValueError('session does not refer to this engine')
        request = dict(operation=operation, actor=actor, session=ref, closed=False)
        self._validate_request(request)
        # Do not give the authority the object used later for response checking.
        result, value = await self.authority.execute(deepcopy(request), effect)
        self._validate_result(result, request)
        return result, value

    async def navigate(self, actor, session, url):
        return await self._execute('input', actor, session, lambda: self.engine.navigate(url))

    async def screenshot(self, actor, session):
        return await self._execute('observe', actor, session, self.engine.screenshot)

    async def click(self, actor, session, x, y):
        return await self._execute('input', actor, session, lambda: self.engine.click(x, y))

    async def key(self, actor, session, key):
        return await self._execute('input', actor, session, lambda: self.engine.key(key))

    async def takeover(self, actor, session):
        return (await self._execute('takeover', actor, session))[0]

    async def release(self, actor, session):
        return (await self._execute('release', actor, session))[0]

    async def close(self, actor, session):
        return (await self._execute('close', actor, session, self.engine.close))[0]


def __getattr__(name: str) -> Any:
    if name in ('WPEBrowserTransport', 'WPENativeDriver'):
        from . import wpe_driver
        return getattr(wpe_driver, name)
    if name == 'WPEAgentContract':
        from . import actions
        return actions.WPEAgentContract
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
