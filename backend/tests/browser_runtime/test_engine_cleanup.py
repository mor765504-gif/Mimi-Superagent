"""Real BrowserEngine lifecycle with isolated, deterministic owned resources."""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from adapters.browser_runtime.engine import BrowserEngine


class EngineCleanupTest(unittest.IsolatedAsyncioTestCase):
    def make_engine(self):
        page = Mock(screenshot=AsyncMock(return_value=b'png'))
        resources = [Mock(close=AsyncMock(return_value=None)), Mock(close=AsyncMock(return_value=None)),
                     Mock(stop=AsyncMock(return_value=None))]
        methods = [resources[0].close, resources[1].close, resources[2].stop]
        return BrowserEngine(page, *resources), resources, methods

    def assert_pending(self, engine, resources, indices):
        for index, name in enumerate(('_context', '_browser', '_playwright')):
            self.assertIs(getattr(engine, name), resources[index] if index in indices else None)
        self.assertEqual(engine._closed, not indices)

    async def test_resource_cancellation_retains_remaining_and_retry_cleans_them(self):
        for stage in range(3):
            with self.subTest(stage=stage):
                engine, resources, methods = self.make_engine()
                methods[stage].side_effect = [asyncio.CancelledError(), None]
                with self.assertRaises(asyncio.CancelledError):
                    await engine.close()
                self.assert_pending(engine, resources, list(range(stage, 3)))
                for index, method in enumerate(methods):
                    self.assertEqual(method.await_count, int(index <= stage))
                with self.assertRaisesRegex(RuntimeError, 'closed'):
                    await engine.screenshot()
                engine._page.screenshot.assert_not_awaited()
                await engine.close()
                self.assert_pending(engine, resources, [])
                await engine.close()
                self.assertEqual([method.await_count for method in methods],
                                 [2 if index == stage else 1 for index in range(3)])

    async def test_task_cancellation_at_each_stage_preserves_owned_resources(self):
        for stage in range(3):
            with self.subTest(stage=stage):
                engine, resources, methods = self.make_engine()
                entered = asyncio.Event()

                async def block():
                    entered.set()
                    await asyncio.Event().wait()

                methods[stage].side_effect = block
                task = asyncio.create_task(engine.close())
                await asyncio.wait_for(entered.wait(), 1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assert_pending(engine, resources, list(range(stage, 3)))
                methods[stage].side_effect = None
                await engine.close()
                self.assert_pending(engine, resources, [])
                self.assertEqual([method.await_count for method in methods],
                                 [2 if index == stage else 1 for index in range(3)])

    async def test_failure_at_each_stage_attempts_other_resources_and_retries_only_failed(self):
        for stage in range(3):
            with self.subTest(stage=stage):
                engine, resources, methods = self.make_engine()
                failure = RuntimeError('close failed')
                methods[stage].side_effect = failure
                for attempt in (1, 2):
                    with self.assertRaises(RuntimeError) as raised:
                        await engine.close()
                    self.assertIs(raised.exception, failure)
                    self.assert_pending(engine, resources, [stage])
                    self.assertEqual([method.await_count for method in methods],
                                     [attempt if index == stage else 1 for index in range(3)])
                methods[stage].side_effect = None
                await engine.close()
                self.assert_pending(engine, resources, [])

    async def test_repeated_cancellation_never_reports_cleanup_success(self):
        engine, resources, methods = self.make_engine()
        methods[0].side_effect = asyncio.CancelledError()
        for attempt in (1, 2):
            with self.assertRaises(asyncio.CancelledError):
                await engine.close()
            self.assert_pending(engine, resources, [0, 1, 2])
            self.assertEqual([method.await_count for method in methods], [attempt, 0, 0])
        methods[0].side_effect = None
        await engine.close()
        self.assert_pending(engine, resources, [])

    async def test_multiple_failures_retain_each_failed_resource(self):
        engine, resources, methods = self.make_engine()
        methods[0].side_effect = RuntimeError('context failure')
        methods[2].side_effect = RuntimeError('driver failure')
        with self.assertRaisesRegex(RuntimeError, 'context failure'):
            await engine.close()
        self.assert_pending(engine, resources, [0, 2])
        methods[0].side_effect = None
        with self.assertRaisesRegex(RuntimeError, 'driver failure'):
            await engine.close()
        self.assert_pending(engine, resources, [2])
        methods[2].side_effect = None
        await engine.close()
        self.assertEqual([method.await_count for method in methods], [2, 1, 3])

    async def test_concurrent_close_waits_for_actual_cleanup(self):
        engine, resources, methods = self.make_engine()
        entered, release = asyncio.Event(), asyncio.Event()

        async def block():
            entered.set()
            await release.wait()

        methods[0].side_effect = block
        first = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        second = asyncio.create_task(engine.close())
        await asyncio.sleep(0)
        self.assertFalse(second.done())
        self.assert_pending(engine, resources, [0, 1, 2])
        with self.assertRaises(RuntimeError):
            await engine.screenshot()
        release.set()
        await asyncio.wait_for(asyncio.gather(first, second), 1)
        self.assert_pending(engine, resources, [])
        self.assertEqual([method.await_count for method in methods], [1, 1, 1])

    async def test_cancelled_waiter_does_not_cancel_active_cleanup(self):
        engine, resources, methods = self.make_engine()
        entered, release = asyncio.Event(), asyncio.Event()

        async def block():
            entered.set()
            await release.wait()

        methods[0].side_effect = block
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
        self.assert_pending(engine, resources, [])
        self.assertEqual([method.await_count for method in methods], [1, 1, 1])

    async def test_concurrent_retry_propagates_persistent_failure(self):
        engine, resources, methods = self.make_engine()
        methods[0].side_effect = RuntimeError('persistent failure')
        results = await asyncio.gather(engine.close(), engine.close(), return_exceptions=True)
        self.assertTrue(all(isinstance(result, RuntimeError) for result in results))
        self.assert_pending(engine, resources, [0])
        self.assertEqual([method.await_count for method in methods], [2, 1, 1])

    async def test_concurrent_waiter_retries_after_active_close_cancelled(self):
        engine, resources, methods = self.make_engine()
        entered = asyncio.Event()

        async def block_once():
            if methods[1].await_count == 1:
                entered.set()
                await asyncio.Event().wait()

        methods[1].side_effect = block_once
        first = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        second = asyncio.create_task(engine.close())
        await asyncio.sleep(0)
        self.assertFalse(second.done())
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        await asyncio.wait_for(second, 1)
        self.assert_pending(engine, resources, [])
        self.assertEqual([method.await_count for method in methods], [1, 2, 1])

    async def test_caller_timeout_retains_resource_for_explicit_retry(self):
        engine, resources, methods = self.make_engine()
        entered = asyncio.Event()

        async def block():
            entered.set()
            await asyncio.Event().wait()

        methods[2].side_effect = block
        task = asyncio.create_task(engine.close())
        await asyncio.wait_for(entered.wait(), 1)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(task, 0.01)
        self.assertTrue(task.done())
        self.assert_pending(engine, resources, [2])
        methods[2].side_effect = None
        await engine.close()
        self.assert_pending(engine, resources, [])
        self.assertEqual([method.await_count for method in methods], [1, 1, 2])

    async def test_no_resources_close_is_idempotent(self):
        engine = BrowserEngine(None)
        await engine.close()
        await engine.close()
        self.assertTrue(engine._closed)
