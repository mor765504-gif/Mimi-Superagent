"""Host-owned NativeExecutor observation hook for the existing U16 Core port.

Native event table remains the sole provenance journal. Projection is rebuilt per
request from currently authorized Runtime facts; coverage is deliberately unknown.
"""
import json
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from engineering.parallel_control.ui26_org_actual import DomainError, FileObservations
from deploy.mimi_cli.mimi_org_actual_features import build


def _native_executor(adapter):
    # The gateway routes both Hermes and process attempts. Only its native
    # branch supplies this observer, including when mounted without a router.
    from mimi_orchestration.executor_router import ExecutorRouter
    from mimi_orchestration.native_executor import NativeExecutor
    executor = adapter.native if isinstance(adapter, ExecutorRouter) else adapter
    if not isinstance(executor, NativeExecutor):
        raise ValueError('attached_unhooked_native_executor_required')
    return executor


class _PreparedObservations:
    def __init__(self, source_id, kind):
        self.source_id, self.kind, self.rows, self.proofs = source_id, kind, [], {}

    def read(self, seats, now):
        # Original FileObservations implements window, dedupe, attribution and
        # unknown coverage. Private view is deleted even on errors.
        with tempfile.TemporaryDirectory(prefix='mimi-org-view-') as directory:
            path = Path(directory)/'observations.jsonl'
            path.write_text(''.join(json.dumps(row, ensure_ascii=False)+'\n' for row in self.rows))
            result = FileObservations(path, source_id=self.source_id, source_kind=self.kind).read(seats, now)
        # The ephemeral view's mtime is not a native source update time.
        result['source']['file_updated_at'] = None
        result['current']['file_updated_at'] = None
        refs = {self.source_id + ':' + str(i): row.get('_native_proof')
                for i, row in enumerate(self.rows, 1) if row.get('_native_proof')}
        def restore(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in ('ref', 'evidence_ref') and item in refs:
                        value[key] = refs[item]
                    else:
                        restore(item)
            elif isinstance(value, list):
                for item in value: restore(item)
        restore(result)
        for row in result['calls'] + result['unassigned']:
            if row.get('event_id') in self.proofs:
                row['native_proof'] = dict(self.proofs[row['event_id']])
        return result


class _NativePort:
    def __init__(self, port, native, profiles, scope, mapping, source):
        self.port, self.native, self.profiles, self.scope = port, native, profiles, scope
        self.mapping, self.source, self.lock = mapping, source, threading.RLock()
        self.kind = source.kind

    def call(self, operation, payload, identity):
        with self.lock:
            if (self.native.adapter is not self.adapter or
                    (self.adapter is not self.executor and self.adapter.native is not self.executor) or
                    self.executor.bridge.executor is not self.executor or
                    self.executor.event is not self.hook):
                raise DomainError(503, 'ORG_NATIVE_SOURCE_CHANGED', 'Native observation hook is no longer attached')
            if self.profiles.scope(identity) != self.scope:
                raise DomainError(403, 'ORG_ACCESS_DENIED', 'Organization scope is not authorized')
            store = self.native.store
            with store.lock:
                tasks = {t['task_id']: t for t in store.all('tasks')}
                attempts = {a['attempt_id']: a for a in store.all('attempts')}
                events = store.all('events')
            service, peer = self.profiles.services[self.scope], self.profiles.ports[self.scope]
            rows, proofs, authorized, seen = [], {}, {}, set()
            for event in events:
                if event.get('kind') != 'execution_started':
                    continue
                attempt = attempts.get(event.get('attempt_id'))
                # ProcessExecutor uses the same journal and event kinds. Its
                # events must never become native organization observations.
                if attempt and attempt.get('execution_binding', {}).get('backend_kind', 'hermes') != 'hermes':
                    continue
                task = tasks.get(attempt.get('task_id')) if attempt else None
                ref = task.get('ui26_turn_ref') if task else None
                if not isinstance(ref, dict) or ref.get('scope') != list(self.scope):
                    continue
                oid = ref.get('operation_id')
                if not isinstance(oid, str) or not oid:
                    raise DomainError(403, 'ORG_SOURCE_AUTH_INVALID', 'Source operation identity unavailable')
                try:
                    descriptor = service.validate_operation(peer, oid)
                    route = service.resolve(descriptor['native_sid'])
                    if route['route_id'] != descriptor['route_id']:
                        raise ValueError('route changed')
                except Exception as exc:
                    raise DomainError(403, 'ORG_SOURCE_AUTH_CHANGED', 'Source C1 authorization changed') from exc
                caller = route.get('bot_id')
                target = self.mapping.get(task.get('execution_profile_ref'))
                if attempt.get('native_ref') != event.get('native_ref'):
                    continue
                if attempt['attempt_id'] in seen:
                    continue
                seen.add(attempt['attempt_id'])
                eid = event.get('event_id')
                if not isinstance(eid, str) or not eid or not isinstance(event.get('evidence_ref'), str):
                    continue
                record = dict(event_id=eid, call_id=eid, run_id=attempt['attempt_id'],
                              occurred_at=event.get('org_observed_at') if event.get('org_capture') == 'native-event-hook-v1' else None, caller_seat_id=caller, seat_id=target, _native_proof=event['evidence_ref'])
                rows.append(record); proofs[eid] = dict(event_id=eid, evidence_ref=event['evidence_ref'],
                    task_id=task['task_id'], attempt_id=attempt['attempt_id'], operation_id=oid,
                    route_id=descriptor['route_id'], target_profile=task.get('execution_profile_ref'))
                # Running view is based on actual current native attempt state;
                # never synthesize a start time for legacy events.
                if record['occurred_at'] and attempt.get('phase') not in ('TERMINAL', 'RECONCILING') and not attempt.get('quiet'):
                    rows.append(dict(run_id=attempt['attempt_id'], seat=target, started=record['occurred_at'], _native_proof=event['evidence_ref']))
                authorized[oid] = (descriptor['route_id'], descriptor['authorization_generation'])
            # Revalidate all source references immediately before entering the
            # original Core port; no C1 resolver runs while its Store lock is held.
            for oid, expected in authorized.items():
                try:
                    d = service.validate_operation(peer, oid)
                    if (d['route_id'], d['authorization_generation']) != expected:
                        raise ValueError('authorization changed')
                except Exception as exc:
                    raise DomainError(403, 'ORG_SOURCE_AUTH_CHANGED', 'Source C1 authorization changed') from exc
            self.source.rows, self.source.proofs = rows, proofs
            return self.port.call(operation, payload, identity)


def install(*, app, native, profile_host, core_host, scope, config, clock=None):
    """Install one instance hook and App port; return idempotent owned cleanup."""
    if not isinstance(config, dict) or not isinstance(config.get('profile_seats'), dict):
        raise ValueError('explicit_profile_seat_mapping_required')
    mapping = dict(config['profile_seats'])
    if any(not isinstance(k, str) or not k or not isinstance(v, str) or not v for k, v in mapping.items()):
        raise ValueError('invalid_profile_seat_mapping')
    core_config = {k:v for k,v in config.items() if k != 'profile_seats'}
    # build validates a file reader before it is replaced by the native view.
    # Registry path is never read as observations.
    core_config['observations_path'] = core_config['registry_path']
    if core_config.get('coverage_path') is not None:
        raise ValueError('native_coverage_not_proven')
    port = build(core_host=core_host, profile_host=profile_host, scope=scope, config=core_config, clock=clock)['services']['org_actual']
    if port.service is None:
        raise ValueError('native_writer_must_be_explicitly_enabled')
    adapter = native.adapter
    executor = _native_executor(adapter)
    if executor.bridge.executor is not executor or hasattr(executor, '_org_native_hook_owner'):
        raise ValueError('attached_unhooked_native_executor_required')
    source = _PreparedObservations(core_config['observation_source_id'], port.kind)
    port.service.observations = source
    mounted = _NativePort(port, native, profile_host, scope, mapping, source)
    original = executor.event
    guard = threading.RLock()
    mounted.lock = guard
    def hook(attempt_id, kind, evidence, fact_id=None):
        with guard:
            if 'org_observed_at' in evidence or 'org_capture' in evidence:
                return original(attempt_id, kind, evidence, fact_id)
            # NativeExecutor ignores new evidence when event_id already exists;
            # legacy/replayed events therefore retain their original payload.
            enriched = dict(evidence, org_observed_at=datetime.now(timezone.utc).isoformat(), org_capture='native-event-hook-v1')
            return original(attempt_id, kind, enriched, fact_id)
    absent = object()
    mounted.adapter, mounted.executor, mounted.hook = adapter, executor, hook
    previous = app.services.get('org_actual', absent)
    executor._org_native_hook_owner = hook
    executor.event = hook
    app.services['org_actual'] = mounted
    def cleanup():
        with guard:
            if getattr(executor, '_org_native_hook_owner', None) is hook:
                if executor.event is hook:
                    executor.event = original
                    del executor._org_native_hook_owner
            if app.services.get('org_actual') is mounted:
                if previous is absent: app.services.pop('org_actual', None)
                else: app.services['org_actual'] = previous
    return cleanup
