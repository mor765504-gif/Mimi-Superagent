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
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit


_ROUTINE_KINDS = ('routine_result', 'mimi_routine_result/1', 'routine_evidence')
_ROUTINE_ALLOWED_KEYS = frozenset({
    'kind', 'type', 'provider', 'job_id', 'run_id', 'result_ref',
    'expected_sha256', 'content_sha256', 'sha256',
    'principal', 'profile', 'seat_id', 'session_id', 'owner',
})
_ROUTINE_FORBIDDEN_KEYS = frozenset({
    'text', 'body', 'content', 'authenticated', 'allowed_seats', 'allowed_sessions', 'routine_producer',
})


def _parse_routine_payload(ref):
    from assisthub_core.ui26_routines import RoutineError
    if isinstance(ref, str):
        raw = ref.strip()
        if raw.startswith('routine://'):
            parsed = urlsplit(raw)
            provider = unquote(parsed.netloc)
            parts = [unquote(part) for part in parsed.path.lstrip('/').split('/') if part]
            if not provider or len(parts) != 2 or parsed.fragment:
                raise RoutineError('INVALID_REQUEST', 'Invalid routine URI reference', 400)
            data = {'kind': 'mimi_routine_result/1', 'provider': provider, 'job_id': parts[0], 'run_id': parts[1]}
            if parsed.query:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                for k, vals in query.items():
                    if k not in _ROUTINE_ALLOWED_KEYS or k in ('kind', 'type', 'provider', 'job_id', 'run_id') or len(vals) != 1:
                        raise RoutineError('INVALID_REQUEST', 'Invalid routine query parameter', 400)
                    data[k] = vals[0]
            ref = data
        elif raw.startswith('routine:'):
            rest = raw[len('routine:'):]
            if rest.lstrip().startswith('{'):
                try:
                    ref = json.loads(rest)
                except ValueError as exc:
                    raise RoutineError('INVALID_REQUEST', 'Invalid routine JSON reference', 400) from exc
            else:
                digest = None
                if '@sha256:' in rest:
                    rest, digest = rest.rsplit('@sha256:', 1)
                parts = rest.split(':', 2)
                if len(parts) != 3 or any(not p for p in parts):
                    raise RoutineError('INVALID_REQUEST', 'Invalid routine reference', 400)
                ref = {'kind': 'mimi_routine_result/1', 'provider': parts[0], 'job_id': parts[1], 'run_id': parts[2]}
                if digest is not None:
                    ref['expected_sha256'] = digest
        elif raw.startswith('{'):
            try:
                ref = json.loads(raw)
            except ValueError as exc:
                raise RoutineError('INVALID_REQUEST', 'Invalid routine JSON reference', 400) from exc
        else:
            raise RoutineError('INVALID_REQUEST', 'Routine evidence reference required', 400)
    if not isinstance(ref, dict):
        raise RoutineError('INVALID_REQUEST', 'Routine evidence descriptor required', 400)
    if _ROUTINE_FORBIDDEN_KEYS & ref.keys() or set(ref) - _ROUTINE_ALLOWED_KEYS:
        raise RoutineError('INVALID_REQUEST', 'Unsupported routine evidence field', 400)
    if 'kind' in ref and ref['kind'] not in _ROUTINE_KINDS:
        raise RoutineError('INVALID_REQUEST', 'Invalid routine evidence kind', 400)
    if 'type' in ref and ref['type'] not in _ROUTINE_KINDS:
        raise RoutineError('INVALID_REQUEST', 'Invalid routine evidence type', 400)
    out = {'kind': 'mimi_routine_result/1'}
    for key in ('provider', 'job_id', 'run_id'):
        val = ref.get(key)
        if not isinstance(val, str) or not val.strip() or '\0' in val:
            raise RoutineError('INVALID_REQUEST', f'Routine {key} required', 400)
        out[key] = val
    for key in ('result_ref', 'principal', 'profile', 'seat_id', 'session_id', 'owner'):
        if key in ref and ref[key] is not None:
            val = ref[key]
            if not isinstance(val, str) or not val.strip() or '\0' in val:
                raise RoutineError('INVALID_REQUEST', f'Invalid routine {key}', 400)
            out[key] = val
    digests = []
    for key in ('expected_sha256', 'content_sha256', 'sha256'):
        if key in ref and ref[key] is not None:
            val = ref[key]
            if not isinstance(val, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', val):
                raise RoutineError('RESULT_TAMPERED', 'Invalid routine SHA-256 digest', 400)
            digests.append(val.lower())
    if 'result_ref' in out and '@sha256:' in out['result_ref']:
        _, ref_digest = out['result_ref'].rsplit('@sha256:', 1)
        if not re.fullmatch(r'[0-9a-f]{64}', ref_digest):
            raise RoutineError('RESULT_TAMPERED', 'Invalid routine result_ref SHA-256 digest', 400)
        digests.append(ref_digest)
    if len(set(digests)) > 1:
        raise RoutineError('RESULT_TAMPERED', 'Conflicting routine SHA-256 digests', 409)
    if digests:
        out['expected_sha256'] = digests[0]
    return out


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
        self.browser_selector = browser_selector
        from deploy.hermes.ui26_routines import HermesJobs
        from deploy.hermes.ui26_routines_hook import NativeResults
        self.options = {'routine_providers': {'hermes': HermesJobs(request, NativeResults(self.home/'cron/output'))},
                        'routine_bindings': self.bindings,
                        'routine_producer_selectors': {producer_selector: browser_selector}}
        self._lifecycle = None
        self._hook = None
        self._services = None
        self._wired_targets = []
        self.close_result = None

    def resolve_routine_evidence(self, ref, *, services=None):
        """Strictly read-only live verification and readback of routine evidence.

        Resolves current host identity on every call, delegates authorization,
        terminal 'succeeded' status check, provider readback, and SHA-256
        verification to RoutineService.read_authorized_result without writing
        pending_views, last_viewed_at, personal memory, or new grants.
        """
        from assisthub_core.ui26_routines import RoutineError
        payload = _parse_routine_payload(ref)
        active = services if services is not None else self._services
        if not isinstance(active, dict):
            raise RoutineError('ROUTINE_VERIFIER_UNAVAILABLE', 'Routine service is not bound', 503)
        guard = active.get('routines_guard')
        reader = getattr(guard, 'read_authorized_result', None)
        if not callable(reader):
            raise RoutineError('ROUTINE_VERIFIER_UNAVAILABLE', 'Authorized routine reader is unavailable', 503)
        identity_for = active.get('ui26.routine_identity') or active.get('ui26.identity_for')
        if not callable(identity_for):
            raise RoutineError('AUTH_REQUIRED', 'Trusted host identity resolver unavailable', 401)
        identity = identity_for(self.browser_selector)
        if not isinstance(identity, dict) or identity.get('authenticated') is not True or not identity.get('principal'):
            raise RoutineError('AUTH_REQUIRED', 'Trusted host identity required', 401)
        if identity.get('routine_producer') is True:
            raise RoutineError('ROUTINE_FORBIDDEN', 'Producer selector cannot consume routine evidence', 403)
        return reader(payload, identity)

    def _bind_orchestration(self, runner):
        self._unbind_orchestration()
        verifier = self.resolve_routine_evidence
        orchestration = getattr(runner, '_mimi_orchestration', None)
        runtime = getattr(orchestration, 'runtime', None)
        if runtime is not None and hasattr(runtime, 'routine_verifier'):
            runtime.routine_verifier = verifier
            self._wired_targets.append((runtime, 'routine_verifier', verifier))
        bridge = getattr(runner, '_mimi_native_bridge', None)
        input_bridge = getattr(bridge, 'input_bridge', None)
        if input_bridge is not None and hasattr(input_bridge, 'routine_verifier'):
            input_bridge.routine_verifier = verifier
            self._wired_targets.append((input_bridge, 'routine_verifier', verifier))

    def _unbind_orchestration(self):
        for target, attr, fn in self._wired_targets:
            if getattr(target, attr, None) == fn:
                setattr(target, attr, None)
        self._wired_targets.clear()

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
                except RoutineError as error:
                    if error.code in ('JOB_DELETED', 'INVALID_SOURCE', 'SOURCE_ERROR') or error.status == 404:
                        deferred.append(job_id)
                        continue
                    identity = self._services['ui26.routine_identity'](self.producer_selector)
                    binding = self._services['routines_guard'].bindings.get(('hermes', job_id))
                    revoked = (not isinstance(identity, dict) or identity.get('authenticated') is not True or
                        (binding is not None and (identity.get('principal') not in binding.get('principals', ()) or
                         (binding.get('profile') and binding['profile'] != identity.get('profile')) or
                         (binding.get('seat_id') and binding['seat_id'] not in (identity.get('allowed_seats') or ())) or
                         (binding.get('session_id') and binding['session_id'] not in (identity.get('allowed_sessions') or ())))))
                    if binding is None or not revoked or error.code not in ('AUTH_REQUIRED', 'ROUTINE_FORBIDDEN'):
                        raise
                    deferred.append(job_id)
                except PermissionError:
                    identity = self._services['ui26.routine_identity'](self.producer_selector)
                    binding = self._services['routines_guard'].bindings.get(('hermes', job_id))
                    revoked = (not isinstance(identity, dict) or identity.get('authenticated') is not True or
                        (binding is not None and (identity.get('principal') not in binding.get('principals', ()) or
                         (binding.get('profile') and binding['profile'] != identity.get('profile')) or
                         (binding.get('seat_id') and binding['seat_id'] not in (identity.get('allowed_seats') or ())) or
                         (binding.get('session_id') and binding['session_id'] not in (identity.get('allowed_sessions') or ())))))
                    if binding is None or not revoked:
                        raise
                    deferred.append(job_id)
                except Exception as error:
                    if getattr(error, 'status', None) == 404 or getattr(error, 'code', None) == 404:
                        deferred.append(job_id)
                        continue
                    raise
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
            self._bind_orchestration(runner)
            self._lifecycle = _start_gateway_start_cron_and_housekeeping(runner)
        except BaseException:
            self._unbind_orchestration()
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
        self._unbind_orchestration()
        with hooks._FACTORY_LOCK:
            if hooks._HOOK is not self._hook:
                raise RuntimeError('native_routine_hook_ownership_lost')
            hooks._HOOK = None
        self.close_result = {'state':'closed_with_deferred_reconciliation' if deferred else 'closed', 'deferred_job_ids':deferred}
        self._hook = self._lifecycle = self._services = None
        return self.close_result
