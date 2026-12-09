import unittest
from unittest.mock import AsyncMock

from adapters.browser_runtime.engine import BrowserEngine


class SmokeEnvironmentTest(unittest.IsolatedAsyncioTestCase):
    async def test_private_environment_preserves_inherited_home_and_cleans_up(self):
        import importlib.util
        import os
        from pathlib import Path
        from unittest.mock import patch

        path = Path(__file__).resolve().parent / 'support/linux_smoke.py'
        spec = importlib.util.spec_from_file_location('br01_smoke', path)
        smoke = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(smoke)
        protected = {key: os.environ.get(key) for key in ('HOME', 'home', 'CODEX_HOME')}
        keys = ('XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME',
                'XDG_RUNTIME_DIR', 'PLAYWRIGHT_BROWSERS_PATH', 'TMPDIR')
        original = {key: os.environ.get(key) for key in keys}
        observed = []

        async def inspect(out, executable, tmp):
            root = Path(tmp)
            observed.append(root)
            self.assertEqual({key: os.environ.get(key) for key in protected}, protected)
            for key in keys:
                value = Path(os.environ[key])
                self.assertEqual(value.parent, root)
                self.assertEqual(value.stat().st_mode & 0o777, 0o700)
            self.assertEqual(Path(os.environ['TMPDIR']).name, 'chrome-profile-root')
            return 0

        try:
            with patch.object(smoke, 'run_in_private_dir', side_effect=inspect):
                self.assertEqual(await smoke.run_child(Path('/unused'), '/unused'), 0)
            self.assertEqual(len(observed), 1)
            self.assertFalse(observed[0].exists())
            self.assertEqual({key: os.environ.get(key) for key in protected}, protected)
        finally:
            for key, value in original.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


class EngineTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.page = unittest.mock.Mock()
        self.page.goto = AsyncMock()
        self.page.screenshot = AsyncMock(return_value=b'png')
        self.page.mouse.click = AsyncMock()
        self.page.keyboard.press = AsyncMock()
        self.context = unittest.mock.Mock(close=AsyncMock())
        self.browser = unittest.mock.Mock(close=AsyncMock())
        self.engine = BrowserEngine(self.page, self.context, self.browser)

    async def test_observation_and_input(self):
        self.assertEqual(await self.engine.screenshot(), b'png')
        await self.engine.click(12, 34)
        await self.engine.key('Enter')
        self.page.mouse.click.assert_awaited_once_with(12, 34)
        self.page.keyboard.press.assert_awaited_once_with('Enter')

    async def test_navigation_and_closed_fence(self):
        await self.engine.navigate('file:///tmp/fixture.html')
        self.page.goto.assert_awaited_once_with('file:///tmp/fixture.html', wait_until='load')
        with self.assertRaises(ValueError):
            await self.engine.navigate('')
        await self.engine.close()
        with self.assertRaises(RuntimeError):
            await self.engine.navigate('file:///tmp/fixture.html')

    async def test_invalid_input_does_not_reach_page(self):
        for value in (-1, float('nan'), True):
            with self.assertRaises(ValueError):
                await self.engine.click(value, 1)
        with self.assertRaises(ValueError):
            await self.engine.key('')
        self.page.mouse.click.assert_not_awaited()
        self.page.keyboard.press.assert_not_awaited()

    async def test_failure_does_not_disable_session(self):
        self.page.screenshot.side_effect = [RuntimeError('temporary'), b'png']
        with self.assertRaises(RuntimeError):
            await self.engine.screenshot()
        self.assertEqual(await self.engine.screenshot(), b'png')

    async def test_close_failure_still_closes_browser_and_fences_effects(self):
        self.context.close.side_effect = RuntimeError('cleanup')
        with self.assertRaises(RuntimeError):
            await self.engine.close()
        self.browser.close.assert_awaited_once()
        with self.assertRaisesRegex(RuntimeError, '^cleanup$'):
            await self.engine.close()
        self.assertEqual(self.context.close.await_count, 2)
        self.browser.close.assert_awaited_once()
        with self.assertRaises(RuntimeError):
            await self.engine.click(1, 1)
        self.page.mouse.click.assert_not_awaited()


class BindingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import asyncio
        from copy import deepcopy
        from assisthub_core import enterprise_contracts as cb
        from adapters.browser_runtime.engine import BoundBrowserSession
        self.cb = cb
        token = lambda n: 'opaque:' + format(n, '032x')
        self.session = dict(customer_domain=token(1), identity=token(2), profile_ref=token(3),
                            runtime_instance=token(4), generation=1, control_owner=token(2))
        self.actor, self.other = token(2), token(5)
        self.engine = unittest.mock.Mock()
        self.engine.navigate = AsyncMock()
        self.engine.screenshot = AsyncMock(return_value=b'png')
        self.engine.click = AsyncMock()
        self.engine.key = AsyncMock()
        self.engine.close = AsyncMock()

        class FixtureAuthority:
            def __init__(self, ref):
                self.ref, self.closed, self.lock = deepcopy(ref), False, asyncio.Lock()
            async def execute(self, request, effect=None):
                async with self.lock:
                    # Apply the fixture only to a temporary state. Commit it
                    # after a successful effect, never on effect failure.
                    class State:
                        def __init__(self, ref, closed):
                            self.ref, self.closed = deepcopy(ref), closed
                        def current(self): return deepcopy(self.ref), self.closed
                        def apply(self, ref, closed): self.ref, self.closed = deepcopy(ref), closed
                    pending = State(self.ref, self.closed)
                    result = cb.cb_fixture_operation(pending, request)
                    value = None
                    if result['outcome'] == 'success' and effect:
                        value = await effect()
                    self.ref, self.closed = pending.ref, pending.closed
                    return result, value
        self.authority = FixtureAuthority(self.session)
        self.bound = BoundBrowserSession(self.engine, self.authority, self.session,
                                         cb.validate_cb_operational_request, cb.validate_cb_result)

    async def test_c_b_transitions_and_stale_fence(self):
        result, png = await self.bound.screenshot(self.actor, self.session)
        self.assertEqual((result['outcome'], png), ('success', b'png'))
        denied_nav, _ = await self.bound.navigate(self.other, self.session, 'file:///fixture')
        self.assertEqual(denied_nav['reason'], 'not_owner')
        self.engine.navigate.assert_not_awaited()
        allowed_nav, _ = await self.bound.navigate(self.actor, self.session, 'file:///fixture')
        self.assertEqual(allowed_nav['outcome'], 'success')
        self.engine.navigate.assert_awaited_once_with('file:///fixture')
        denied, _ = await self.bound.click(self.other, self.session, 1, 2)
        self.assertEqual(denied['reason'], 'not_owner')
        self.engine.click.assert_not_awaited()
        takeover = await self.bound.takeover(self.other, self.session)
        with self.assertRaises(self.cb.ContractError):
            await self.bound.key(self.actor, self.session, 'Enter')
        self.engine.key.assert_not_awaited()
        current = takeover['session']
        await self.bound.key(self.other, current, 'Enter')
        released = await self.bound.release(self.other, current)
        closed = await self.bound.close(self.actor, released['session'])
        self.assertTrue(closed['closed'])
        self.engine.close.assert_awaited_once()

    async def test_failed_effect_does_not_transition_and_wrong_instance_rejected(self):
        self.engine.click.side_effect = RuntimeError('effect failed')
        with self.assertRaisesRegex(RuntimeError, 'effect failed'):
            await self.bound.click(self.actor, self.session, 1, 2)
        self.assertEqual(self.authority.ref, self.session)
        wrong = dict(self.session, runtime_instance='opaque:' + 'f' * 32)
        with self.assertRaisesRegex(ValueError, 'engine'):
            await self.bound.screenshot(self.actor, wrong)
        self.engine.screenshot.assert_not_awaited()
