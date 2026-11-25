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
        return (self.native if kind == 'hermes'
                else self.process if kind == 'process'
                else self.oar if kind == 'oar'
                else None)

    async def ensure_started(self, attempt_id, basis, execution_binding):
        pinned = self._binding(attempt_id)
        if pinned is not None and canonical(pinned) != canonical(execution_binding):
            return {'status': 'CONFLICT', 'error': 'IDEMPOTENCY_CONFLICT'}
        adapter = self._backend(pinned if pinned is not None else execution_binding)
        if adapter is None:
            return {'status': 'WAIT_CAPABILITY', 'error': 'executor_unavailable'}
        return await adapter.ensure_started(attempt_id, basis, execution_binding)

    async def observe(self, attempt_id):
        binding = self._binding(attempt_id)
        adapter = self._backend(binding) if binding is not None else None
        if adapter is None:
            return {'status': 'UNKNOWN', 'error': 'executor_unavailable'}
        return await adapter.observe(attempt_id)

    def _by_reference(self, native_ref):
        with self.store.lock:
            row = self.store.connection.execute(
                'SELECT content FROM mimi_native_bindings WHERE native_ref=?', (canonical(native_ref),)).fetchone()
            if row is not None:
                return self._backend(json.loads(row[0])['execution_binding'])
        return None

    async def deliver(self, delivery_id, native_ref, input, basis):
        adapter = self._by_reference(native_ref)
        if adapter is None:
            return {'status': 'CONFLICT', 'error': 'NATIVE_BINDING_MISMATCH'}
        return await adapter.deliver(delivery_id, native_ref, input, basis)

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
        nudge_fn = getattr(adapter, 'nudge', None)
        if callable(nudge_fn):
            return await nudge_fn(attempt_id, native_ref, payload)
        return {'status': 'CAPABILITY_UNAVAILABLE', 'error': 'NUDGE_UNAVAILABLE'}
