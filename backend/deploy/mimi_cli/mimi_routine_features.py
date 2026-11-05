"""Owned pinned Hermes cron lifecycle and U22 application composition.

Construct with the current authenticated native jobs HTTP transport, trusted
explicit job bindings, owned Hermes home and a distinct producer selector.
Merge ``options`` into the application options; after app construction call
``await start(runner, app.services)`` on the runner's event loop. On runtime
shutdown (not on view unmount) call ``await close()`` before closing Core or the
loop. No job is created or cancelled. All current invocation checks remain in
Core and the existing native jobs transport.
"""
import asyncio
from pathlib import Path


async def _reconcile(function, *args, **kwargs):
    """Run synchronous Core/HTTP work off-loop, retaining profile context.

    A cancelled caller must still join the worker before releasing hook ownership.
    """
    worker = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await worker
        raise


class RoutineFeatures:
    def __init__(self, *, home, request, bindings, producer_selector, browser_selector='live-owner'):
        if not callable(request) or not isinstance(producer_selector, str) or not producer_selector or producer_selector == browser_selector:
            raise ValueError('trusted_jobs_transport_and_distinct_producer_required')
        if not isinstance(bindings, (list, tuple)):
            raise ValueError('explicit_routine_bindings_required')
        self.home = Path(home).resolve(strict=True)
        self.bindings = [dict(b) for b in bindings]
        ids = set()
        for b in self.bindings:
            job_id = b.get('job_id')
            if b.get('provider') != 'hermes' or not isinstance(job_id, str) or not job_id or job_id in ids:
                raise ValueError('unique_native_job_bindings_required')
            ids.add(job_id)
        self.job_ids = ids
        self.producer_selector = producer_selector
        from deploy.hermes.ui26_routines import HermesJobs
        from deploy.hermes.ui26_routines_hook import NativeResults
        self.options = {'routine_providers': {'hermes': HermesJobs(request, NativeResults(self.home/'cron/output'))},
                        'routine_bindings': self.bindings,
                        'routine_producer_selectors': {producer_selector: browser_selector}}
        self._lifecycle = None
        self._hook = None
        self._services = None
        self.close_result = None

    def _reconcile_authorized(self):
        from assisthub_core.ui26_routines import RoutineError
        hook = self._hook
        original = hook.job_ids
        deferred = []
        try:
            for job_id in sorted(original):
                hook.job_ids = {job_id}
                try:
                    hook.tick()
                except (PermissionError, RoutineError) as error:
                    identity = self._services['ui26.routine_identity'](self.producer_selector)
                    binding = self._services['routines_guard'].bindings.get(('hermes', job_id))
                    revoked = (not isinstance(identity, dict) or identity.get('authenticated') is not True or
                        (binding is not None and (identity.get('principal') not in binding.get('principals', ()) or
                         (binding.get('profile') and binding['profile'] != identity.get('profile')) or
                         (binding.get('seat_id') and binding['seat_id'] not in (identity.get('allowed_seats') or ())) or
                         (binding.get('session_id') and binding['session_id'] not in (identity.get('allowed_sessions') or ())))))
                    if binding is None or not revoked or (isinstance(error, RoutineError) and error.code not in ('AUTH_REQUIRED','ROUTINE_FORBIDDEN')):
                        raise
                    deferred.append(job_id)
        finally:
            hook.job_ids = original
        return deferred

    async def start(self, runner, services):
        if self._lifecycle is not None:
            raise RuntimeError('cron_already_started')
        from hermes_constants import get_hermes_home
        from deploy.mimi_cli.ui26_host import native_routine_hook
        from deploy.hermes import ui26_routines_hook as hooks
        from gateway import run as gateway_run
        from gateway.run import _start_gateway_start_cron_and_housekeeping
        native_root = Path(gateway_run.__file__).resolve().parents[1]
        for relative, (_, replacements) in hooks._PATCHES.items():
            source = (native_root/relative).read_text()
            if any(source.count(after) != 1 for _, after in replacements):
                raise ValueError('patched_native_routine_hooks_required: ' + relative)
        if get_hermes_home().resolve() != self.home or getattr(runner, '_primary_profile_name', None) != 'default':
            raise ValueError('owned_default_native_profile_required')
        hook = await _reconcile(native_routine_hook, services, producer_selector=self.producer_selector, home=self.home, job_ids=self.job_ids)
        hooks.configure(hook)
        self._hook = hook
        self._services = services
        try:
            await _reconcile(self._reconcile_authorized)
            self._lifecycle = _start_gateway_start_cron_and_housekeeping(runner)
        except BaseException:
            with hooks._FACTORY_LOCK:
                if hooks._HOOK is hook:
                    hooks._HOOK = None
            self._hook = self._services = None
            raise
        return self

    async def close(self):
        if self._lifecycle is None:
            return
        from gateway.run import _stop_cron_provider
        from cron.scheduler import get_running_job_ids
        from deploy.hermes import ui26_routines_hook as hooks
        stop, provider, ticker, housekeeping = self._lifecycle
        stop.set()
        _stop_cron_provider(provider)
        # Keep the event loop, Core and hook alive while accepted jobs finish.
        while ticker.is_alive() or housekeeping.is_alive() or get_running_job_ids():
            await asyncio.sleep(0.1)
        deferred = await _reconcile(self._reconcile_authorized)
        with hooks._FACTORY_LOCK:
            if hooks._HOOK is not self._hook:
                raise RuntimeError('native_routine_hook_ownership_lost')
            hooks._HOOK = None
        self.close_result = {'state':'closed_with_deferred_reconciliation' if deferred else 'closed', 'deferred_job_ids':deferred}
        self._hook = self._lifecycle = self._services = None
        return self.close_result
