"""Default-profile gateway service; never owns a WeCom connection."""
import asyncio
import logging
import sys
import threading

from .consumer import OutboxConsumer

log = logging.getLogger(__name__)


def live_gateway():
    # Do not import gateway.run in standalone/CLI processes: it has startup side effects.
    module = sys.modules.get('gateway.run')
    runner = getattr(module, '_gateway_runner_ref', lambda:None)()
    if runner is None or getattr(runner, '_primary_profile_name', None) != 'default':
        return None, None
    from gateway.config import Platform
    return runner, runner._authorization_adapter(Platform.WECOM, 'default')


class GatewayService:
    """Bridge deadline-worker registration to the already-running gateway loop."""
    def __init__(self, ctx):
        self.ctx = ctx
        self.stop_event = threading.Event()
        self.task = None
        self.loop = None
        self.thread = threading.Thread(target=self._await_gateway, name='wecom-outbox-bootstrap', daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.loop is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._cancel)

    def _cancel(self):
        if self.task is not None:
            self.task.cancel()

    def _await_gateway(self):
        while not self.stop_event.is_set():
            try:
                runner, _ = live_gateway()
                loop = getattr(runner, '_gateway_loop', None)
                if loop is not None and loop.is_running() and not loop.is_closed():
                    self.loop = loop
                    loop.call_soon_threadsafe(self._launch)
                    return
            except Exception:
                log.exception('WeCom outbox gateway discovery failed')
            self.stop_event.wait(1)

    def _launch(self):
        if not self.stop_event.is_set():
            self.task = self.ctx.spawn_task(self._run(), name='plugin:wecom_outbox:drain')

    async def _run(self):
        consumer = OutboxConsumer(adapter_provider=lambda:live_gateway()[1])
        while not self.stop_event.is_set():
            try:
                await consumer.process_once()
            except Exception:
                log.exception('WeCom outbox drain failed; spool retained')
            await asyncio.sleep(1)


def register(ctx):
    if ctx.profile_name != 'default':
        return
    service = GatewayService(ctx)
    ctx.on_unload(service.stop)
    service.start()
