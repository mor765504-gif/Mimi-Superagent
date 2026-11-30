"""Isolated browser engine port. Session authorization belongs to the caller.

The caller must fence ownership and generation with each effect; this engine
alone does not implement C-B authority or make takeover atomic.

VNext17 Seam-4 extensions:
- Retains /Applications/ego lite.app (com.citrolabs.ego.lite) discovery with full bundle metadata.
- Adds persistent isolated profile launch (launch_persistent_context) per (environment_id, session_id).
- Adds explicit Seam-4 environment_id binding and VM/remote transport routing (never silent host fallback).
- Adds verified download handoff into the active environment's handoff_dir with SHA-256 receipts.
"""
from __future__ import annotations

import asyncio
import hashlib
import math
import os
import plistlib
import re
import shutil
import subprocess
import time
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol
from urllib.parse import urlsplit

from .selkies_stream import PointerTelemetryTracker

EGOLITE_APP_NAME = 'ego_lite'
EGOLITE_BUNDLE_ID = 'com.citrolabs.ego.lite'
DEFAULT_EGOLITE_APP_PATH = Path('/Applications/ego lite.app')
EGOLITE_EXECUTABLE_NAME = 'ego lite'
EGOLITE_CLI_NAME = 'ego-browser'
ENGINE_FAMILY_WPE = 'wpe-webkit'
OFFICIAL_BROWSER_ENGINE_FAMILY = ENGINE_FAMILY_WPE
ENGINE_FAMILY_EGOLITE = 'ego-lite'
RETIRED_ENGINE_FAMILIES = frozenset({
    'ego-lite',
    'chromium',
    'firefox',
    'chrome',
    'playwright',
})
WPE_EXECUTABLE_CANDIDATES = ('cog', 'wpewebkit-webdriver')
WPE_ROOTFS_COG_PATH = Path('/var/lib/mimi-wpe-rootfs/usr/bin/cog')


def _is_production_runtime() -> bool:
    return os.environ.get('MIMI_PRODUCTION', '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _is_nonempty_executable(path: str | Path | None) -> bool:
    if not path:
        return False
    try:
        candidate = Path(path)
        return candidate.is_file() and candidate.stat().st_size > 0 and os.access(candidate, os.X_OK)
    except OSError:
        return False

VALID_ENV_KINDS = frozenset({'host', 'vm', 'sandbox'})
VALID_ENV_LIFECYCLE = frozenset({
    'creating', 'ready', 'running', 'stopping', 'stopped', 'destroyed', 'error',
})
READY_ENV_STATES = frozenset({'ready', 'running'})

_SAFE_FILENAME_RE = re.compile(r'[^A-Za-z0-9._-]+')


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
    """Seam-4 unified execution environment descriptor consumed by EgoLite runtime."""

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


class BrowserTransportPort(Protocol):
    """Transport port for VM or remote-node EgoLite instances (never silent host fallback)."""

    async def prepare_browser(
        self,
        environment: BrowserEnvironmentBinding,
        *,
        session_id: str,
        profile_dir: str | Path | None = None,
        headless: bool = True,
    ) -> dict[str, Any]:
        """Return {'cdp_url': str, 'instance_ref'?: str, 'remote_downloads_dir'?: str}."""
        ...

    async def transfer_download(
        self,
        environment: BrowserEnvironmentBinding,
        *,
        remote_path: str,
        filename: str,
        source_origin: str = 'about:blank',
    ) -> dict[str, Any]:
        """Copy/verify a guest download into environment.handoff_dir and return its receipt."""
        ...

    async def close_browser(
        self,
        environment: BrowserEnvironmentBinding,
        instance_ref: str | None = None,
    ) -> None: ...


class VMBrowserTransport:
    """Concrete VM/remote EgoLite transport adapter over an explicit CDP endpoint & file fetcher."""

    def __init__(
        self,
        *,
        prepare_fn: Callable[..., Awaitable[dict[str, Any]] | dict[str, Any]],
        fetch_download_fn: Callable[..., Awaitable[bytes] | bytes] | None = None,
        close_fn: Callable[..., Awaitable[None] | None] | None = None,
    ):
        if not callable(prepare_fn):
            raise ValueError('prepare_fn required')
        self._prepare_fn = prepare_fn
        self._fetch_download_fn = fetch_download_fn
        self._close_fn = close_fn

    async def prepare_browser(
        self,
        environment: BrowserEnvironmentBinding,
        *,
        session_id: str,
        profile_dir: str | Path | None = None,
        headless: bool = True,
    ) -> dict[str, Any]:
        res = self._prepare_fn(
            environment=environment,
            session_id=session_id,
            profile_dir=str(profile_dir) if profile_dir is not None else None,
            headless=headless,
        )
        if asyncio.iscoroutine(res) or hasattr(res, '__await__'):
            res = await res
        if not isinstance(res, dict) or not _valid_text(res.get('cdp_url'), max_len=1024):
            raise EnvironmentTransportError(
                503,
                'VM_TRANSPORT_UNAVAILABLE',
                'VM browser transport did not return a valid cdp_url',
            )
        return dict(res)

    async def transfer_download(
        self,
        environment: BrowserEnvironmentBinding,
        *,
        remote_path: str,
        filename: str,
        source_origin: str = 'about:blank',
    ) -> dict[str, Any]:
        if self._fetch_download_fn is None:
            # Shared-mount VM path: verify the file already resides inside environment.handoff_dir.
            candidate = Path(remote_path).resolve()
            handoff_root = Path(environment.handoff_dir).resolve()
            if not candidate.is_file():
                raise EnvironmentTransportError(
                    503,
                    'VM_DOWNLOAD_TRANSFER_FAILED',
                    f'guest download missing at {remote_path}',
                )
            if handoff_root not in candidate.parents and candidate.parent != handoff_root:
                raw = candidate.read_bytes()
                return write_verified_handoff_file(
                    handoff_root,
                    filename or candidate.name,
                    raw,
                    environment_id=environment.environment_id,
                    node_id=environment.node_id,
                    session_id=environment.session_id,
                    source_origin=source_origin,
                    transport_mode='vm_shared_mount',
                )
            raw = candidate.read_bytes()
            return {
                'filename': candidate.name,
                'path': str(candidate),
                'handoff_dir': str(handoff_root),
                'size_bytes': len(raw),
                'sha256': hashlib.sha256(raw).hexdigest(),
                'mime_type': 'application/octet-stream',
                'environment_id': environment.environment_id,
                'node_id': environment.node_id,
                'session_id': environment.session_id,
                'source_origin': _safe_origin(source_origin),
                'transport': 'vm_shared_mount',
                'created_at': time.time(),
            }
        data = self._fetch_download_fn(
            environment=environment,
            remote_path=remote_path,
            filename=filename,
        )
        if asyncio.iscoroutine(data) or hasattr(data, '__await__'):
            data = await data
        if not isinstance(data, (bytes, bytearray)):
            raise EnvironmentTransportError(
                503,
                'VM_DOWNLOAD_TRANSFER_FAILED',
                'VM download fetcher returned invalid bytes',
            )
        return write_verified_handoff_file(
            environment.handoff_dir,
            filename,
            bytes(data),
            environment_id=environment.environment_id,
            node_id=environment.node_id,
            session_id=environment.session_id,
            source_origin=source_origin,
            transport_mode='vm_transport',
        )

    async def close_browser(
        self,
        environment: BrowserEnvironmentBinding,
        instance_ref: str | None = None,
    ) -> None:
        if self._close_fn is None:
            return
        res = self._close_fn(environment=environment, instance_ref=instance_ref)
        if asyncio.iscoroutine(res) or hasattr(res, '__await__'):
            await res


def discover_egolite_app(app_path: str | Path | None = None) -> dict[str, Any]:
    """Discover the local EgoLite macOS app bundle without fabricating readiness."""
    raw_override = os.environ.get('MIMI_EGOLITE_APP') if app_path is None else None
    bundle = Path(app_path if app_path is not None else (raw_override or DEFAULT_EGOLITE_APP_PATH))
    base = {
        'browser_app': EGOLITE_APP_NAME,
        'available': False,
        'ready': False,
        'app_path': str(bundle),
        'executable': None,
        'bundle_id': None,
        'version': None,
        'scm_revision': None,
        'product_dir_name': None,
        'framework_version': None,
        'url_schemes': [],
        'cli_path': shutil.which(EGOLITE_CLI_NAME),
        'reason': None,
    }
    if not bundle.is_dir():
        base['reason'] = 'egolite_bundle_missing'
        return base

    info_plist = bundle / 'Contents' / 'Info.plist'
    exe_name = EGOLITE_EXECUTABLE_NAME
    bundle_id = None
    version = None
    scm_revision = None
    product_dir_name = None
    url_schemes: list[str] = []
    if info_plist.is_file():
        try:
            with info_plist.open('rb') as fh:
                plist = plistlib.load(fh)
        except (OSError, plistlib.InvalidFileException, ValueError):
            base['reason'] = 'egolite_invalid_plist'
            return base
        if not isinstance(plist, dict):
            base['reason'] = 'egolite_invalid_plist'
            return base
        raw_bid = plist.get('CFBundleIdentifier')
        if isinstance(raw_bid, str) and raw_bid.strip():
            bundle_id = raw_bid.strip()
        raw_ver = plist.get('CFBundleShortVersionString') or plist.get('CFBundleVersion')
        if isinstance(raw_ver, str) and raw_ver.strip():
            version = raw_ver.strip()
        raw_scm = plist.get('SCMRevision')
        if isinstance(raw_scm, str) and raw_scm.strip():
            scm_revision = raw_scm.strip()
        raw_prod = plist.get('CrProductDirName')
        if isinstance(raw_prod, str) and raw_prod.strip():
            product_dir_name = raw_prod.strip()
        raw_url_types = plist.get('CFBundleURLTypes')
        if isinstance(raw_url_types, list):
            for entry in raw_url_types:
                if isinstance(entry, dict) and isinstance(entry.get('CFBundleURLSchemes'), list):
                    for scheme in entry['CFBundleURLSchemes']:
                        if isinstance(scheme, str) and scheme.strip() and scheme.strip() not in url_schemes:
                            url_schemes.append(scheme.strip())
        raw_exe = plist.get('CFBundleExecutable')
        if isinstance(raw_exe, str) and raw_exe.strip() and '/' not in raw_exe and '..' not in raw_exe:
            exe_name = raw_exe.strip()
    elif info_plist.exists():
        base['reason'] = 'egolite_invalid_plist'
        return base

    fw_current = bundle / 'Contents' / 'Frameworks' / 'ego Framework.framework' / 'Versions' / 'Current'
    if fw_current.exists():
        try:
            base['framework_version'] = fw_current.resolve().name
        except OSError:
            pass

    exe_path = bundle / 'Contents' / 'MacOS' / exe_name
    base['bundle_id'] = bundle_id
    base['version'] = version
    base['scm_revision'] = scm_revision
    base['product_dir_name'] = product_dir_name
    base['url_schemes'] = url_schemes
    if not exe_path.is_file():
        base['reason'] = 'egolite_executable_missing'
        return base
    if not os.access(exe_path, os.X_OK):
        base['reason'] = 'egolite_executable_not_executable'
        return base

    base['available'] = True
    base['ready'] = True
    base['executable'] = str(exe_path)
    base['official_agent_browser'] = False
    base['retired_as_agent_browser'] = True
    base['official_engine_family'] = ENGINE_FAMILY_WPE
    return base


def discover_executable(
    app_path: str | Path | None = None,
    *,
    allow_isolated_test_compat: bool = False,
):
    """Discover the official WPE WebKit runtime executable.

    Never falls back to legacy EgoLite, Chrome, Chromium, or Playwright in
    normal/production operation. Legacy bundle lookup requires explicit
    ``allow_isolated_test_compat=True`` outside production mode.
    """
    wpe_override = os.environ.get('MIMI_WPE_EXECUTABLE')
    if wpe_override and _is_nonempty_executable(wpe_override):
        return wpe_override
    for name in WPE_EXECUTABLE_CANDIDATES:
        found = shutil.which(name)
        if found and _is_nonempty_executable(found):
            return found
    if _is_nonempty_executable(WPE_ROOTFS_COG_PATH):
        return str(WPE_ROOTFS_COG_PATH)
    if allow_isolated_test_compat and not _is_production_runtime():
        override = os.environ.get('FRUGAL_BROWSER_EXECUTABLE')
        if override:
            return override
        egolite = discover_egolite_app(app_path)
        return egolite['executable'] if egolite['available'] else None
    return None


def activate_egolite_window(app_path: str | Path | None = None) -> dict[str, Any]:
    """Bring /Applications/ego lite.app to foreground for human takeover on macOS."""
    info = discover_egolite_app(app_path)
    if not info['ready']:
        return {'activated': False, 'reason': info['reason'], 'app_path': info['app_path']}
    if os.uname().sysname != 'Darwin':
        return {'activated': False, 'reason': 'macos_required', 'app_path': info['app_path']}
    try:
        proc = subprocess.run(
            ['open', '-a', info['app_path']],
            capture_output=True,
            text=True,
            timeout=5,
            stdin=subprocess.DEVNULL,
        )
        return {
            'activated': proc.returncode == 0,
            'returncode': proc.returncode,
            'app_path': info['app_path'],
            'bundle_id': info['bundle_id'],
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {'activated': False, 'reason': str(exc), 'app_path': info['app_path']}


class BrowserEngine:
    def __init__(
        self,
        page,
        context=None,
        browser=None,
        playwright=None,
        *,
        user_data_dir: str | Path | None = None,
        downloads_dir: str | Path | None = None,
        environment: BrowserEnvironmentBinding | None = None,
        session_id: str | None = None,
        cdp_url: str | None = None,
        transport: BrowserTransportPort | None = None,
        transport_instance_ref: str | None = None,
        headless: bool = True,
        executable: str | None = None,
    ):
        self._page = page
        self._context = context
        self._browser = browser
        self._playwright = playwright
        self._closed = False
        self._closing = False
        self._close_lock = asyncio.Lock()
        self._close_error = None
        self.user_data_dir = str(Path(user_data_dir).resolve()) if user_data_dir is not None else None
        self.downloads_dir = str(Path(downloads_dir).resolve()) if downloads_dir is not None else None
        self.environment = environment
        self.session_id = session_id or (environment.session_id if environment is not None else None)
        self.cdp_url = cdp_url
        self._transport = transport
        self._transport_instance_ref = transport_instance_ref
        self.headless = bool(headless)
        self.executable = executable
        self._downloads: list[dict[str, Any]] = []
        self._scene_generation = 1
        self._window_generation = 1
        self._pointer = PointerTelemetryTracker(
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    @property
    def scene_generation(self) -> int:
        return self._scene_generation

    @property
    def window_generation(self) -> int:
        return self._window_generation

    @property
    def environment_id(self) -> str | None:
        return self.environment.environment_id if self.environment is not None else None

    @property
    def node_id(self) -> str | None:
        return self.environment.node_id if self.environment is not None else None

    @property
    def transport_mode(self) -> str:
        if self._transport is not None:
            return 'vm_transport'
        if self.cdp_url:
            return 'cdp'
        if self.user_data_dir:
            return 'egolite_persistent'
        return 'egolite_ephemeral'

    def environment_metadata(self) -> dict[str, Any]:
        return {
            'browser_app': EGOLITE_APP_NAME,
            'transport_mode': self.transport_mode,
            'environment_id': self.environment_id,
            'node_id': self.node_id,
            'session_id': self.session_id,
            'user_data_dir': self.user_data_dir,
            'downloads_dir': self.downloads_dir,
            'headless': self.headless,
            'persistent_profile': self.user_data_dir is not None,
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
        transport: BrowserTransportPort | None = None,
        session_id: str | None = None,
        accept_downloads: bool = True,
        engine_family: str | None = None,
        wpe_platform: str = 'wayland',
        wpe_backend: Any = None,
        allow_isolated_test_compat: bool = False,
    ):
        """Launch Mimi Browser (WPE WebKit 2.54.x native), failing closed on retired engines.

        ``ENGINE_FAMILY_WPE`` (``'wpe-webkit'``) is the sole official Agent Browser
        runtime. Passing ``cdp_url``, legacy ``engine_family`` (``'ego-lite'``,
        ``'chromium'``, ``'firefox'``), or omitting WPE in normal/production calls
        raises ``EnvironmentTransportError(410, 'LEGACY_BROWSER_ENGINE_RETIRED', ...)``.
        """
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

        if (
            not allow_isolated_test_compat
            or environment is not None
            or _is_production_runtime()
        ):
            requested = normalized_family or ('cdp' if cdp_url else 'unspecified')
            raise EnvironmentTransportError(
                410,
                'LEGACY_BROWSER_ENGINE_RETIRED',
                f'Legacy browser engine ({requested}) is retired; only {ENGINE_FAMILY_WPE!r} is supported',
            )

        env_binding: BrowserEnvironmentBinding | None = None
        if environment is not None:
            env_binding = validate_environment_binding(
                environment,
                expected_session_id=session_id,
                require_browser=True,
                require_ready=True,
            )

        effective_downloads: Path | None = None
        if env_binding is not None:
            handoff_root = Path(env_binding.handoff_dir).resolve()
            if downloads_path is not None:
                candidate_dl = Path(downloads_path).resolve()
                if candidate_dl != handoff_root and handoff_root not in candidate_dl.parents:
                    raise EnvironmentTransportError(
                        400,
                        'DOWNLOADS_OUTSIDE_HANDOFF_DIR',
                        'downloads_path must stay inside environment.handoff_dir',
                    )
                effective_downloads = candidate_dl
            else:
                effective_downloads = handoff_root
            if env_binding.kind == 'host':
                effective_downloads.mkdir(mode=0o700, parents=True, exist_ok=True)
        elif downloads_path is not None:
            effective_downloads = Path(downloads_path).resolve()
            effective_downloads.mkdir(mode=0o700, parents=True, exist_ok=True)

        # Seam-4: VM environment MUST use VM/remote transport or explicit VM CDP endpoint.
        transport_instance_ref: str | None = None
        effective_cdp_url = cdp_url
        if env_binding is not None and env_binding.kind == 'vm':
            if transport is not None:
                prepared = await transport.prepare_browser(
                    env_binding,
                    session_id=session_id or env_binding.session_id,
                    profile_dir=user_data_dir,
                    headless=headless,
                )
                effective_cdp_url = prepared['cdp_url']
                transport_instance_ref = prepared.get('instance_ref')
            elif not effective_cdp_url:
                raise EnvironmentTransportError(
                    503,
                    'VM_TRANSPORT_UNAVAILABLE',
                    f'VM environment {env_binding.environment_id} requires VM browser transport or cdp_url; host fallback forbidden',
                )

        from playwright.async_api import async_playwright
        p = await async_playwright().start()
        browser = context = None
        vp = dict(viewport) if viewport is not None else {'width': 1366, 'height': 900}
        try:
            if effective_cdp_url:
                browser = await p.chromium.connect_over_cdp(effective_cdp_url)
                if browser.contexts:
                    context = browser.contexts[0]
                else:
                    context = await browser.new_context(
                        locale=locale,
                        viewport=vp,
                        accept_downloads=accept_downloads,
                    )
                page = context.pages[0] if context.pages else await context.new_page()
                return cls(
                    page,
                    context,
                    browser,
                    p,
                    user_data_dir=user_data_dir,
                    downloads_dir=effective_downloads,
                    environment=env_binding,
                    session_id=session_id,
                    cdp_url=effective_cdp_url,
                    transport=transport,
                    transport_instance_ref=transport_instance_ref,
                    headless=headless,
                    executable=None,
                )

            executable = executable or discover_executable(allow_isolated_test_compat=True)
            launch_kwargs: dict[str, Any] = {
                'headless': headless,
                'chromium_sandbox': True,
            }
            if executable:
                launch_kwargs['executable_path'] = executable
            if args is not None:
                launch_kwargs['args'] = list(args)
            if effective_downloads is not None:
                launch_kwargs['downloads_path'] = str(effective_downloads)

            if user_data_dir is not None:
                profile_path = Path(user_data_dir).resolve()
                profile_path.mkdir(mode=0o700, parents=True, exist_ok=True)
                context = await p.chromium.launch_persistent_context(
                    str(profile_path),
                    locale=locale,
                    viewport=vp,
                    accept_downloads=accept_downloads,
                    **launch_kwargs,
                )
                page = context.pages[0] if context.pages else await context.new_page()
                return cls(
                    page,
                    context,
                    None,
                    p,
                    user_data_dir=profile_path,
                    downloads_dir=effective_downloads,
                    environment=env_binding,
                    session_id=session_id,
                    headless=headless,
                    executable=executable,
                )

            browser = await p.chromium.launch(**launch_kwargs)
            context = await browser.new_context(
                locale=locale,
                viewport=vp,
                accept_downloads=accept_downloads,
            )
            page = await context.new_page()
            return cls(
                page,
                context,
                browser,
                p,
                downloads_dir=effective_downloads,
                environment=env_binding,
                session_id=session_id,
                headless=headless,
                executable=executable,
            )
        except BaseException:
            try:
                if context:
                    await context.close()
            finally:
                try:
                    if browser:
                        await browser.close()
                finally:
                    try:
                        await p.stop()
                    finally:
                        if transport is not None and env_binding is not None:
                            try:
                                await transport.close_browser(env_binding, transport_instance_ref)
                            except Exception:
                                pass
            raise

    @classmethod
    async def connect_over_cdp(
        cls,
        cdp_url: str,
        *,
        environment: BrowserEnvironmentBinding | dict[str, Any] | None = None,
        transport: BrowserTransportPort | None = None,
        session_id: str | None = None,
        downloads_path: str | Path | None = None,
        viewport: dict[str, int] | None = None,
        allow_isolated_test_compat: bool = False,
    ):
        if not _valid_text(cdp_url, max_len=1024):
            raise ValueError('invalid cdp_url')
        return await cls.launch(
            cdp_url=cdp_url,
            environment=environment,
            transport=transport,
            session_id=session_id,
            downloads_path=downloads_path,
            viewport=viewport,
            allow_isolated_test_compat=allow_isolated_test_compat,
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
        return not self._closing and not self._closed

    def _require_open(self):
        if self._closing or self._closed:
            raise RuntimeError('browser session closed')

    @staticmethod
    def _validate_xy(x, y):
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in (x, y)):
            raise ValueError('invalid coordinates')
        return float(x), float(y)

    async def navigate(self, url):
        self._require_open()
        if not isinstance(url, str) or not url:
            raise ValueError('invalid URL')
        await self._page.goto(url, wait_until='load')
        self._scene_generation += 1
        self._window_generation += 1
        self._pointer.sync_generations(
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def screenshot(self):
        self._require_open()
        return await self._page.screenshot(type='png')

    async def move(self, x, y, *, action_id: str | None = None):
        self._require_open()
        nx, ny = self._validate_xy(x, y)
        await self._page.mouse.move(nx, ny)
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

    async def mouse_down(self, x, y, *, button: str = 'left', action_id: str | None = None):
        self._require_open()
        nx, ny = self._validate_xy(x, y)
        await self._page.mouse.move(nx, ny)
        await self._page.mouse.down(button=button)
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

    async def mouse_up(self, x, y, *, button: str = 'left', action_id: str | None = None):
        self._require_open()
        nx, ny = self._validate_xy(x, y)
        await self._page.mouse.move(nx, ny)
        await self._page.mouse.up(button=button)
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

    async def drag(self, x1, y1, x2, y2, *, action_id: str | None = None):
        self._require_open()
        sx, sy = self._validate_xy(x1, y1)
        ex, ey = self._validate_xy(x2, y2)
        await self._page.mouse.move(sx, sy)
        await self._page.mouse.down()
        await self._page.mouse.move((sx + ex) / 2.0, (sy + ey) / 2.0)
        await self._page.mouse.move(ex, ey)
        await self._page.mouse.up()
        self._scene_generation += 1
        self._pointer.record(
            'drag_start',
            sx,
            sy,
            button_down=True,
            drag_origin={'x': sx, 'y': sy},
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )
        self._pointer.record(
            'drag_end',
            ex,
            ey,
            button_down=False,
            drag_origin={'x': sx, 'y': sy},
            action_id=action_id,
            confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    async def click(self, x, y, *, action_id: str | None = None):
        self._require_open()
        nx, ny = self._validate_xy(x, y)
        await self._page.mouse.click(nx, ny)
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

    def mark_pointer_stationary(self) -> dict[str, Any]:
        return self._pointer.mark_stationary(
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )

    def pointer_state(self) -> dict[str, Any]:
        return self._pointer.snapshot()

    async def key(self, key):
        self._require_open()
        if not isinstance(key, str) or not key or len(key) > 128:
            raise ValueError('invalid key')
        await self._page.keyboard.press(key)

    async def current_url(self) -> str:
        self._require_open()
        return str(getattr(self._page, 'url', '') or '')

    def _target_handoff_dir(self) -> Path:
        if self.environment is not None:
            return Path(self.environment.handoff_dir).resolve()
        if self.downloads_dir is not None:
            return Path(self.downloads_dir).resolve()
        raise EnvironmentTransportError(
            400,
            'HANDOFF_DIR_UNCONFIGURED',
            'no environment handoff_dir or downloads_dir configured for browser downloads',
        )

    async def download_from_trigger(
        self,
        trigger: Callable[[], Awaitable[Any]],
        *,
        filename: str | None = None,
        timeout_ms: int = 30000,
    ) -> dict[str, Any]:
        """Execute a page trigger that starts a browser download and land it in handoff_dir."""
        self._require_open()
        handoff_root = self._target_handoff_dir()
        async with self._page.expect_download(timeout=timeout_ms) as dl_info:
            await trigger()
        download = await dl_info.value
        suggested = filename or getattr(download, 'suggested_filename', None) or 'download.bin'
        src_url = getattr(download, 'url', None) or getattr(self._page, 'url', 'about:blank')

        if self._transport is not None and self.environment is not None:
            remote_path = await download.path()
            if not remote_path:
                raise EnvironmentTransportError(503, 'VM_DOWNLOAD_TRANSFER_FAILED', 'remote download path unavailable')
            receipt = await self._transport.transfer_download(
                self.environment,
                remote_path=str(remote_path),
                filename=suggested,
                source_origin=src_url,
            )
        else:
            handoff_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            safe_name = sanitize_download_filename(suggested)
            stem = Path(safe_name).stem or 'download'
            suffix = Path(safe_name).suffix
            dest = handoff_root / safe_name
            counter = 1
            while dest.exists():
                dest = handoff_root / f'{stem}_{counter}{suffix}'
                counter += 1
            await download.save_as(str(dest))
            raw = dest.read_bytes()
            receipt = {
                'filename': dest.name,
                'path': str(dest.resolve()),
                'handoff_dir': str(handoff_root),
                'size_bytes': len(raw),
                'sha256': hashlib.sha256(raw).hexdigest(),
                'mime_type': 'application/octet-stream',
                'environment_id': self.environment_id,
                'node_id': self.node_id,
                'session_id': self.session_id,
                'source_origin': _safe_origin(src_url),
                'transport': self.transport_mode,
                'created_at': time.time(),
            }
        self._downloads.append(deepcopy(receipt))
        return receipt

    async def save_download_bytes(
        self,
        filename: str,
        data: bytes,
        *,
        source_origin: str = 'about:blank',
        mime_type: str = 'application/octet-stream',
    ) -> dict[str, Any]:
        """Persist verified download bytes directly into the active environment's handoff_dir."""
        self._require_open()
        handoff_root = self._target_handoff_dir()
        receipt = write_verified_handoff_file(
            handoff_root,
            filename,
            data,
            environment_id=self.environment_id,
            node_id=self.node_id,
            session_id=self.session_id,
            source_origin=source_origin,
            transport_mode=self.transport_mode,
            mime_type=mime_type,
        )
        self._downloads.append(deepcopy(receipt))
        return receipt

    def list_downloads(self) -> list[dict[str, Any]]:
        return deepcopy(self._downloads)

    async def close(self):
        # Fence effects immediately, but retain ownership until each awaited
        # cleanup confirms completion. No detached cleanup outlives the caller.
        self._closing = True
        self._pointer.mark_paused(
            reason_state='disconnected',
            clear_confirmed=True,
            scene_generation=self._scene_generation,
            window_generation=self._window_generation,
        )
        async with self._close_lock:
            errors = []
            for attribute, method in (('_context', 'close'), ('_browser', 'close'), ('_playwright', 'stop')):
                resource = getattr(self, attribute)
                if resource is None:
                    continue
                try:
                    await getattr(resource, method)()
                except asyncio.CancelledError as exc:
                    # The interrupted resource and all later resources remain
                    # owned for the next close under the same lifecycle.
                    self._close_error = exc
                    raise
                except Exception as exc:
                    # EgoLite (Chromium 156) with --no-startup-window may exit immediately
                    # when its final context closes, causing Playwright to raise
                    # TargetClosedError even though the target is already cleanly closed.
                    if attribute in ('_context', '_browser') and type(exc).__name__ == 'TargetClosedError':
                        setattr(self, attribute, None)
                    else:
                        errors.append(exc)
                else:
                    setattr(self, attribute, None)
            if self._transport is not None and self.environment is not None:
                try:
                    await self._transport.close_browser(self.environment, self._transport_instance_ref)
                except asyncio.CancelledError as exc:
                    self._close_error = exc
                    raise
                except Exception as exc:
                    errors.append(exc)
                else:
                    self._transport = None
                    self._transport_instance_ref = None
            self._closed = all(resource is None for resource in
                               (self._context, self._browser, self._playwright, self._transport))
            self._close_error = errors[0] if errors else None
            if errors:
                raise errors[0]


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
