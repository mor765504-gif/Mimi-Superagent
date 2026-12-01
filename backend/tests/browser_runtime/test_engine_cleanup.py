"""Real WPE BrowserEngine lifecycle with isolated, deterministic owned driver."""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from adapters.browser_runtime.engine import BrowserEngine
from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver


class EngineCleanupTest(unittest.IsolatedAsyncioTestCase):
    def make_engine(self):
        driver = Mock(
            screenshot=AsyncMock(return_value=b'png'),
            close=AsyncMock(return_value=None),
            is_ready=Mock(return_value=True),
        )
        return BrowserEngine(driver), driver

    async def test_cancellation_retains_driver_and_retry_cleans_it(self):
        engine, driver = self.make_engine()
        driver.close.side_effect = [asyncio.CancelledError(), None]
        with self.assertRaises(asyncio.CancelledError):
            await engine.close()
        self.assertFalse(engine._closed)
        self.assertEqual(driver.close.await_count, 1)
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            await engine.screenshot()
        driver.screenshot.assert_not_awaited()
        await engine.close()
        self.assertTrue(engine._closed)
        await engine.close()
        self.assertEqual(driver.close.await_count, 2)

    async def test_task_cancellation_preserves_owned_driver(self):
        engine, driver = self.make_engine()
        entered = asyncio.Event()

        async def block():
            entered.set()
            await asyncio.Event().wait()

        driver.close.side_effect = block
        task = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(engine._closed)
        driver.close.side_effect = None
        await engine.close()
        self.assertTrue(engine._closed)
        self.assertEqual(driver.close.await_count, 2)

    async def test_failure_retains_driver_for_retry(self):
        engine, driver = self.make_engine()
        failure = RuntimeError('close failed')
        driver.close.side_effect = failure
        for attempt in (1, 2):
            with self.assertRaises(RuntimeError) as raised:
                await engine.close()
            self.assertIs(raised.exception, failure)
            self.assertFalse(engine._closed)
            self.assertEqual(driver.close.await_count, attempt)
        driver.close.side_effect = None
        await engine.close()
        self.assertTrue(engine._closed)
        self.assertEqual(driver.close.await_count, 3)

    async def test_concurrent_close_waits_for_actual_cleanup(self):
        engine, driver = self.make_engine()
        entered, release = asyncio.Event(), asyncio.Event()

        async def block():
            entered.set()
            await release.wait()

        driver.close.side_effect = block
        first = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        second = asyncio.create_task(engine.close())
        await asyncio.sleep(0)
        self.assertFalse(second.done())
        self.assertFalse(engine._closed)
        with self.assertRaises(RuntimeError):
            await engine.screenshot()
        release.set()
        await asyncio.wait_for(asyncio.gather(first, second), 1)
        self.assertTrue(engine._closed)
        self.assertEqual(driver.close.await_count, 1)

    async def test_cancelled_waiter_does_not_cancel_active_cleanup(self):
        engine, driver = self.make_engine()
        entered, release = asyncio.Event(), asyncio.Event()

        async def block():
            entered.set()
            await release.wait()

        driver.close.side_effect = block
        first = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        second = asyncio.create_task(engine.close())
        await asyncio.sleep(0)
        second.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await second
        self.assertFalse(first.done())
        release.set()
        await asyncio.wait_for(first, 1)
        self.assertTrue(engine._closed)
        self.assertEqual(driver.close.await_count, 1)

    async def test_concurrent_retry_propagates_persistent_failure(self):
        engine, driver = self.make_engine()
        driver.close.side_effect = RuntimeError('persistent failure')
        results = await asyncio.gather(engine.close(), engine.close(), return_exceptions=True)
        self.assertTrue(all(isinstance(result, RuntimeError) for result in results))
        self.assertFalse(engine._closed)
        self.assertEqual(driver.close.await_count, 2)

    async def test_concurrent_waiter_retries_after_active_close_cancelled(self):
        engine, driver = self.make_engine()
        entered = asyncio.Event()

        async def block_once():
            if driver.close.await_count == 1:
                entered.set()
                await asyncio.Event().wait()

        driver.close.side_effect = block_once
        first = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        second = asyncio.create_task(engine.close())
        await asyncio.sleep(0)
        self.assertFalse(second.done())
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await asyncio.wait_for(second, 1)
        self.assertTrue(engine._closed)
        self.assertEqual(driver.close.await_count, 2)

    async def test_caller_timeout_retains_driver_for_explicit_retry(self):
        engine, driver = self.make_engine()
        entered = asyncio.Event()

        async def block():
            entered.set()
            await asyncio.Event().wait()

        driver.close.side_effect = block
        task = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(task, 0.01)
        self.assertTrue(task.done())
        self.assertFalse(engine._closed)
        driver.close.side_effect = None
        await engine.close()
        self.assertTrue(engine._closed)
        self.assertEqual(driver.close.await_count, 2)

    async def test_wpe_driver_close_is_idempotent_and_fences_effects(self):
        backend = InMemoryWPEBackend()
        driver = WPENativeDriver(backend=backend)
        await driver.start()
        engine = BrowserEngine(driver)
        await engine.close()
        await engine.close()
        self.assertTrue(engine._closed)
        self.assertTrue(backend.closed)
        with self.assertRaisesRegex(RuntimeError, 'closed'):
            await engine.screenshot()

    async def test_no_resources_close_is_idempotent(self):
        engine = BrowserEngine(None)
        await engine.close()
        await engine.close()
        self.assertTrue(engine._closed)
