"""Isolated browser engine port. Session authorization belongs to the caller.

The caller must fence ownership and generation with each effect; this engine
alone does not implement C-B authority or make takeover atomic.
"""
import asyncio
import math
import os
import plistlib
from copy import deepcopy
from pathlib import Path
from typing import Protocol, Callable, Awaitable, Any

EGOLITE_APP_NAME = 'ego_lite'
EGOLITE_BUNDLE_ID = 'com.citrolabs.ego.lite'
DEFAULT_EGOLITE_APP_PATH = Path('/Applications/ego lite.app')
EGOLITE_EXECUTABLE_NAME = 'ego lite'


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
        'reason': None,
    }
    if not bundle.is_dir():
        base['reason'] = 'egolite_bundle_missing'
        return base

    info_plist = bundle / 'Contents' / 'Info.plist'
    exe_name = EGOLITE_EXECUTABLE_NAME
    bundle_id = None
    version = None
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
        raw_exe = plist.get('CFBundleExecutable')
        if isinstance(raw_exe, str) and raw_exe.strip() and '/' not in raw_exe and '..' not in raw_exe:
            exe_name = raw_exe.strip()
    elif info_plist.exists():
        base['reason'] = 'egolite_invalid_plist'
        return base

    exe_path = bundle / 'Contents' / 'MacOS' / exe_name
    base['bundle_id'] = bundle_id
    base['version'] = version
    if not exe_path.is_file():
        base['reason'] = 'egolite_executable_missing'
        return base
    if not os.access(exe_path, os.X_OK):
        base['reason'] = 'egolite_executable_not_executable'
        return base

    base['available'] = True
    base['ready'] = True
    base['executable'] = str(exe_path)
    return base


def discover_executable(app_path: str | Path | None = None):
    """Honor explicit override, otherwise discover EgoLite app bundle if available."""
    override = os.environ.get('FRUGAL_BROWSER_EXECUTABLE')
    if override:
        return override
    egolite = discover_egolite_app(app_path)
    return egolite['executable'] if egolite['available'] else None


class BrowserEngine:
    def __init__(self, page, context=None, browser=None, playwright=None):
        self._page = page
        self._context = context
        self._browser = browser
        self._playwright = playwright
        self._closed = False
        self._closing = False
        self._close_lock = asyncio.Lock()
        self._close_error = None

    @classmethod
    async def launch(cls, executable=None, args=None):
        # Same local Playwright launch approach as browser_capture; no CDP socket.
        from playwright.async_api import async_playwright
        p = await async_playwright().start()
        browser = context = None
        try:
            executable = executable or discover_executable()
            browser = await p.chromium.launch(headless=True, chromium_sandbox=True, **({'executable_path': executable} if executable else {}), **({'args': args} if args is not None else {}))
            context = await browser.new_context(locale='en-US', viewport={'width': 1366, 'height': 900})
            page = await context.new_page()
            return cls(page, context, browser, p)
        except BaseException:
            try:
                if context:
                    await context.close()
            finally:
                try:
                    if browser:
                        await browser.close()
                finally:
                    await p.stop()
            raise

    def is_ready(self) -> bool:
        return not self._closing and not self._closed

    def _require_open(self):
        if self._closing or self._closed:
            raise RuntimeError('browser session closed')

    async def navigate(self, url):
        self._require_open()
        if not isinstance(url, str) or not url:
            raise ValueError('invalid URL')
        await self._page.goto(url, wait_until='load')

    async def screenshot(self):
        self._require_open()
        return await self._page.screenshot(type='png')

    async def click(self, x, y):
        self._require_open()
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in (x, y)):
            raise ValueError('invalid coordinates')
        await self._page.mouse.click(x, y)

    async def key(self, key):
        self._require_open()
        if not isinstance(key, str) or not key or len(key) > 128:
            raise ValueError('invalid key')
        await self._page.keyboard.press(key)

    async def close(self):
        # Fence effects immediately, but retain ownership until each awaited
        # cleanup confirms completion. No detached cleanup outlives the caller.
        self._closing = True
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
                    errors.append(exc)
                else:
                    setattr(self, attribute, None)
            self._closed = all(resource is None for resource in
                               (self._context, self._browser, self._playwright))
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
