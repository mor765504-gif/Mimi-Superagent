"""Route the EXISTING task attempts without a second queue, writer or database."""
import json
from .contracts import canonical


class ExecutorRouter:
    def __init__(self, store, native, process=None, oar=None):
        self.store, self.native, self.process, self.oar = store, native, process, oar

    def _binding(self, attempt_id):
        with self.store.lock:
            row = self.store.connection.execute(
                'SELECT content FROM mimi_native_bindings WHERE attempt_id=?', (attempt_id,)).fetchone()
            if row:
                return json.loads(row[0])['execution_binding']
            attempt = self.store.get('attempts', attempt_id)
            return attempt.get('execution_binding', {}) if attempt is not None else None

    def _backend(self, binding):
        kind = (binding or {}).get('backend_kind', 'hermes')
        # Strict backend pinning: NEVER fall back silently between hermes, process, and oar.
        return (self.native if kind == 'hermes'
                else self.process if kind == 'process'
                else self.oar if kind == 'oar'
                else None)

    def preflight(self, execution_binding):
        adapter = self._backend(execution_binding)
        if adapter is None:
            return {
                'status': 'WAIT_CAPABILITY',
                'error': 'executor_unavailable',
                'backend_kind': (execution_binding or {}).get('backend_kind', 'hermes'),
            }
        pf = getattr(adapter, 'preflight', None)
        if not callable(pf):
            return None
        return pf(execution_binding)

    def capabilities(self, attempt_id_or_binding):
        binding = self._binding(attempt_id_or_binding) if isinstance(attempt_id_or_binding, str) else attempt_id_or_binding
        adapter = self._backend(binding) if binding is not None else None
        if adapter is None:
            return {
                'available': False,
                'backend_kind': (binding or {}).get('backend_kind') if isinstance(binding, dict) else None,
                'live_input': False,
                'resume': False,
                'native_session_id': False,
                'cancel_receipt': False,
            }
        cap_fn = getattr(adapter, 'capabilities', None)
        if callable(cap_fn):
            return cap_fn(binding)
        return {
            'available': True,
            'backend_kind': (binding or {}).get('backend_kind', 'hermes'),
            'live_input': False,
            'resume': False,
            'native_session_id': False,
            'cancel_receipt': True,
        }

    async def ensure_started(self, attempt_id, basis, execution_binding):
        pinned = self._binding(attempt_id)
        if pinned is not None and canonical(pinned) != canonical(execution_binding):
            return {'status': 'CONFLICT', 'error': 'IDEMPOTENCY_CONFLICT'}
        effective = pinned if pinned is not None else execution_binding
        adapter = self._backend(effective)
        if adapter is None:
            return {
                'status': 'WAIT_CAPABILITY',
                'error': 'executor_unavailable',
                'backend_kind': (effective or {}).get('backend_kind', 'hermes'),
            }
        return await adapter.ensure_started(attempt_id, basis, execution_binding)

    async def observe(self, attempt_id):
        binding = self._binding(attempt_id)
        adapter = self._backend(binding) if binding is not None else None
        if adapter is None:
            return {'status': 'UNKNOWN', 'error': 'executor_unavailable'}
        return await adapter.observe(attempt_id)

    def _by_reference(self, native_ref):
        target = canonical(native_ref)
        with self.store.lock:
            row = self.store.connection.execute(
                'SELECT content FROM mimi_native_bindings WHERE native_ref=?', (target,)).fetchone()
            if row is not None:
                binding = json.loads(row[0])['execution_binding']
                return self._backend(binding), binding
            for attempt in self.store.all('attempts'):
                if attempt.get('native_ref') is not None and canonical(attempt['native_ref']) == target:
                    binding = attempt.get('execution_binding', {})
                    return self._backend(binding), binding
        return None, None

    async def deliver(self, delivery_id, native_ref, input, basis):
        adapter, binding = self._by_reference(native_ref)
        if adapter is None:
            return {'status': 'CONFLICT', 'error': 'NATIVE_BINDING_MISMATCH'}
        caps = self.capabilities(binding)
        if caps.get('live_input') is False and (binding or {}).get('backend_kind') in ('process', 'oar'):
            return {'status': 'CONFLICT', 'error': 'CAPABILITY_UNAVAILABLE:live_input', 'live_input': False}
        return await adapter.deliver(delivery_id, native_ref, input, basis)

    async def steer(self, attempt_id, native_ref=None, payload=None):
        binding = self._binding(attempt_id)
        adapter = self._backend(binding) if binding is not None else None
        if adapter is None:
            return {'status': 'UNKNOWN', 'error': 'executor_unavailable'}
        caps = self.capabilities(binding)
        if not caps.get('live_input'):
            return {'status': 'CAPABILITY_UNAVAILABLE', 'error': 'CAPABILITY_UNAVAILABLE:live_input', 'live_input': False}
        steer_fn = getattr(adapter, 'steer', None)
        if callable(steer_fn):
            return await steer_fn(attempt_id, native_ref, payload)
        return {'status': 'CAPABILITY_UNAVAILABLE', 'error': 'CAPABILITY_UNAVAILABLE:live_input', 'live_input': False}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        binding = self._binding(attempt_id)
        adapter = self._backend(binding) if binding is not None else None
        if adapter is None:
            return {'status': 'UNKNOWN', 'error': 'executor_unavailable'}
        return await adapter.request_stop(attempt_id, native_ref, stop_id)

    async def recovery_snapshot(self, attempt_id):
        binding = self._binding(attempt_id)
        adapter = self._backend(binding) if binding is not None else None
        if adapter is None:
            return {'status': 'UNKNOWN', 'events': [], 'unknown': ['executor_unavailable']}
        return await adapter.recovery_snapshot(attempt_id)

    async def nudge(self, attempt_id, native_ref=None, payload=None):
        binding = self._binding(attempt_id)
        adapter = self._backend(binding) if binding is not None else None
        if adapter is None:
            return {'status': 'UNKNOWN', 'error': 'executor_unavailable'}
        caps = self.capabilities(binding)
        if caps.get('live_input') is False and (binding or {}).get('backend_kind') in ('process', 'oar'):
            return {'status': 'CAPABILITY_UNAVAILABLE', 'error': 'CAPABILITY_UNAVAILABLE:live_input', 'live_input': False}
        nudge_fn = getattr(adapter, 'nudge', None)
        if callable(nudge_fn):
            return await nudge_fn(attempt_id, native_ref, payload)
        return {'status': 'CAPABILITY_UNAVAILABLE', 'error': 'NUDGE_UNAVAILABLE'}
