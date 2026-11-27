"""Hermes c07501e native delegation bridge; one object per gateway instance.

The short dispatch preparation runs in a thread, using delegate_task's existing
child construction and ACLs. Model work runs in Hermes' native async registry.
SQLite callbacks are marshalled onto the host loop, never executed in workers.
"""
import asyncio
import json
import threading
import uuid


class HermesNativeBridge:
    def __init__(self, loop, resolve_binding, input_bridge=None, *, receipt_reader=None):
        self.loop = loop
        self.resolve_binding = resolve_binding
        self.input_bridge = input_bridge
        self.receipt_reader = receipt_reader
        self.instance_id = uuid.uuid4().hex
        self.tickets = {}
        self.launches = {}
        self.resolved = {}
        self.executor = None

    def attach(self, executor):
        self.executor = executor

    def preflight(self, binding):
        try:
            resolved = self.resolve_binding(binding)
            required = ("parent_agent", "goal", "credentials_cfg", "max_async_children", "session_key",
                        "origin_ui_session_id", "origin_session_id")
            missing = [key for key in required if key not in resolved]
            if missing:
                raise ValueError("missing " + ",".join(missing))
            if not isinstance(resolved["max_async_children"], int) or resolved["max_async_children"] < 1:
                return {"status": "WAIT_RESOURCE", "waiting_reason": "native capacity"}
            # Native SDK path only; do not allow the native config's CLI runner route.
            cfg = resolved["credentials_cfg"]
            if cfg.get("command") or not cfg.get("model"):
                raise ValueError("native model route required; command route unsupported")
            self.resolved[json.dumps(binding, sort_keys=True)] = resolved
        except (ValueError, KeyError, TypeError) as exc:
            return {"status": "WAIT_CAPABILITY", "waiting_reason": str(exc)}
        return None

    def start(self, attempt_id, basis, binding, native_ref):
        resolved = self.resolved.pop(json.dumps(binding, sort_keys=True))
        ticket = _Ticket(self, attempt_id, basis, native_ref, resolved)
        self.tickets[attempt_id] = ticket
        context = resolved.get('scope_context')
        launch = (lambda: context.run(ticket.launch)) if context is not None else ticket.launch
        task = self.loop.create_task(asyncio.to_thread(launch))
        self.launches[attempt_id] = task
        def finished(future):
            # Retrieve exceptions; a crossed boundary remains UNKNOWN, never retry.
            try:
                future.result()
            except Exception as exc:
                self.executor.event(attempt_id, "execution_error", {
                    "error_class": type(exc).__name__, "error": str(exc), "retry_state": "RECONCILING"})
        task.add_done_callback(finished)

    def stop(self, attempt_id):
        ticket = self.tickets.get(attempt_id)
        if ticket is None:
            return False
        ticket.stopped.set()
        from tools.delegate_tool_child_run import _signal_child_stop
        for child in ticket.children_snapshot():
            _signal_child_stop(child, "Managed task stopped")
        return True

    def snapshot(self, attempt_id):
        ticket = self.tickets.get(attempt_id)
        if ticket is None:
            return {"known": False, "reason": "no live instance binding"}
        return {"known": True, "finished": ticket.finished, "quiet": ticket.quiet,
                "sessions": [getattr(c, "session_id", None) for c in ticket.children_snapshot()]}

    async def reconcile(self, attempt_id, row):
        ticket = self.tickets.get(attempt_id)
        if ticket is not None:
            receipt_error = None
            if ticket.result is not None:
                try:
                    ticket.persist_result(on_loop=False)
                except Exception as exc:
                    receipt_error = exc
            if ticket.finished and not ticket.quiet:
                # Native registries only; no model/network operation.
                evidence = ticket.quiet_evidence()
                if evidence is not None:
                    self.executor.event(attempt_id, "execution_quiet", evidence)
                    ticket.quiet = True
            if receipt_error is not None:
                raise receipt_error
            return
        # Read native durable record from SAME host connection. Missing/stale
        # records prove neither death nor quiet (registry finalization can timeout).
        native = (self.receipt_reader(row['content']['execution_binding'], row['native_ref']['delegation_id'])
                  if self.receipt_reader is not None
                  else self.executor.read_native_result(row['native_ref']['delegation_id']))
        if native and native[1] and native[0] in ("completed", "error", "interrupted", "timeout"):
            receipt = json.loads(native[1])
            ref = row["native_ref"]["delegation_id"] + ":result"
            is_timeout = native[0] == "timeout"
            evidence = {
                "receipt_id": (ref + ":timeout") if is_timeout else ref,
                "result_ref": (ref + ":timeout") if is_timeout else ref,
                "receipt": receipt,
                "basis": row["content"]["basis"],
                "recovered": True,
            }
            if is_timeout:
                evidence["placeholder"] = True
            self.executor.event(attempt_id, "execution_finished", evidence)
            # Cold-recovered terminal completed records come from a dead/fenced prior
            # process where live ticket state is absent; emit execution_quiet so the
            # resource pool claim and acceptance checks do not strand forever.
            # Deliberately no quiet event for timeout (not proof of termination) or
            # when the persisted receipt explicitly flags background work active.
            if (
                native[0] == "completed"
                and (not isinstance(receipt, dict) or (receipt.get("quiet") is not False and not receipt.get("background_active")))
            ):
                self.executor.event(attempt_id, "execution_quiet", {
                    "reason": "cold_recovered_completed",
                    "recovered": True,
                    "background_tools": "ended",
                    "subwork": "ended",
                })

    def on_loop(self, method, *args):
        async def call():
            return getattr(self.executor, method)(*args)
        return asyncio.run_coroutine_threadsafe(call(), self.loop).result()


class _Ticket:
    def __init__(self, bridge, attempt_id, basis, native_ref, resolved):
        self.bridge, self.attempt_id, self.basis = bridge, attempt_id, basis
        self.native_ref, self.resolved = native_ref, resolved
        self.stopped = threading.Event()
        self.lock = threading.RLock()
        self.children = []
        self.finished = self.quiet = False
        self.result = None
        self.result_basis = basis

    def children_snapshot(self):
        with self.lock:
            return list(self.children)

    def track_child(self, child):
        with self.lock:
            if child not in self.children:
                self.children.append(child)
                child._mimi_native_ticket = self
        if self.stopped.is_set():
            from tools.delegate_tool_child_run import _signal_child_stop
            _signal_child_stop(child, "Managed task stopped before child attached")

    def validate_ui26(self):
        ref = self.resolved.get('ui26_turn_ref')
        if ref is not None:
            from ui26_native_turn import validate_ref
            validate_ref(self.resolved['ui26_runner'], ref)

    def launch(self):
        self.validate_ui26()
        from tools.delegate_tool import delegate_task
        result = json.loads(delegate_task(
            goal=self.resolved["goal"], context=self.resolved.get("context"),
            parent_agent=self.resolved["parent_agent"], credentials_cfg=self.resolved["credentials_cfg"],
            background=True, _mimi_managed=self))
        if result.get("status") not in ("dispatched", "WAIT_RESOURCE", "WAIT_CAPABILITY"):
            self.bridge.on_loop("event", self.attempt_id, "execution_error", {
                "error_class": "NATIVE_REJECTED", "receipt": result, "retry_state": "RECONCILING"})
        return result

    def dispatch(self, batch):
        self.validate_ui26()
        from tools.delegate_tool_dispatch import _dispatch_unit
        from tools.delegate_tool_child_run import _detach_child, _close_child
        if len(batch.children) != 1:
            raise ValueError("Managed attempt requires exactly one native unit")
        batch.unit_id = self.native_ref["delegation_id"]
        batch._mimi_managed = self
        child = batch.children[0][2]
        self.track_child(child)
        self.native_ref = self.bridge.on_loop("bind_session", self.attempt_id, str(child.session_id))
        if self.bridge.input_bridge is not None:
            self.bridge.input_bridge.bind_child(child, self.attempt_id, self.native_ref, self.basis)
        _detach_child(batch.parent_agent, child)
        routing = {key: self.resolved[key] for key in (
            "session_key", "origin_ui_session_id", "origin_session_id", "max_async_children")}
        routing["parent_session_id"] = getattr(batch.parent_agent, "session_id", None)
        result = _dispatch_unit(batch, batch.unit_id, None, routing)
        if result.get("status") != "dispatched":
            _close_child(child, "Managed admission rejected")
            self.bridge.on_loop("waiting", self.attempt_id, "WAIT_RESOURCE")
            return json.dumps({"status": "WAIT_RESOURCE", "native_ref": self.native_ref, "reason": result})
        return json.dumps(result)

    def run(self, unit, run_native):
        self.bridge.on_loop("event", self.attempt_id, "execution_started", {"basis": self.basis})
        try:
            self.validate_ui26()
            from contextlib import nullcontext
            ref = self.resolved.get('ui26_turn_ref')
            scope = nullcontext()
            if ref is not None:
                from ui26_native_turn import ReferenceBinding, operation_scope
                scope = operation_scope(ReferenceBinding(self.resolved['ui26_runner'], ref))
            turn_scope = nullcontext()
            if ref is not None:
                from mimi_orchestration.gateway import gateway_turn
                turn_scope = gateway_turn(None, None, None)
            from mimi_orchestration.approval_runtime import managed_child_approval_scope
            with scope, turn_scope, managed_child_approval_scope():
                interactive = nullcontext()
                if ref is not None:
                    from mimi_orchestration.approval_runtime import managed_child_interactive_scope
                    bridge = getattr(self.resolved['ui26_runner'], '_ui26_approval_bridge', None)
                    if bridge is not None:
                        def stop_child():
                            self.stopped.set()
                            from tools.delegate_tool_child_run import _signal_child_stop
                            for child in self.children_snapshot(): _signal_child_stop(child, 'Managed task stopped')
                        interactive = managed_child_interactive_scope(bridge, unit.children[0][2],
                            attempt_id=self.attempt_id, session_id=self.resolved['origin_ui_session_id'],
                            binding=scope.binding if hasattr(scope, 'binding') else ReferenceBinding(self.resolved['ui26_runner'], ref),
                            stop=stop_child, stopped=self.stopped.is_set)
                with interactive:
                    result = run_native(unit, honor_parent_interrupt=False)
            self.result = result  # internal evidence persists independently of release authority
        except Exception as exc:
            self.bridge.on_loop("event", self.attempt_id, "execution_error", {
                "error_class": type(exc).__name__, "error": str(exc), "retry_state": "native_exhausted"})
            raise
        else:
            self.result = result
            if self.bridge.input_bridge is not None and hasattr(self.bridge.input_bridge, "result_basis"):
                # C returns only the final request basis with observed response;
                # never substitute latest task requirements for consumed input.
                try:
                    self.result_basis = self.bridge.input_bridge.result_basis(unit.children[0][2])
                except Exception:
                    self.result_basis = None  # Unknown consumption cannot satisfy amended basis.
            # Preserve the actual result returned to Hermes even when our host DB
            # is temporarily unavailable. Reconcile retries this same receipt.
            try:
                self.persist_result(on_loop=True)
            except Exception:
                pass
            return result
        finally:
            self.finished = True
            evidence = self.quiet_evidence()
            if evidence is not None:
                try:
                    self.bridge.on_loop("event", self.attempt_id, "execution_quiet", evidence)
                    self.quiet = True
                except Exception:
                    pass  # Reconcile retries; never alter the native result.

    def persist_result(self, *, on_loop):
        # Internal receipt projection is not external release; keep quiet collection independent.
        ref = self.native_ref["delegation_id"] + ":result"
        evidence = {"receipt_id": ref, "result_ref": ref, "receipt": self.result, "basis": self.result_basis}
        if on_loop:
            return self.bridge.on_loop("event", self.attempt_id, "execution_finished", evidence)
        return self.bridge.executor.event(self.attempt_id, "execution_finished", evidence)

    def quiet_evidence(self):
        from tools.process_registry import process_registry
        children = self.children_snapshot()
        for child in children:
            if not getattr(child, "_mimi_native_cleaned", False) or not getattr(child, "_mimi_native_closed", False):
                return None
            future = getattr(child, "_mimi_native_pending_future", None)
            if future is not None and not future.done():
                return None
            # Includes handed-off work: retain resources until it actually ends.
            owned = process_registry.running_owned_by(getattr(child, "_subagent_id", ""))
            if owned or getattr(child, "_active_children", None):
                return None
            for handed in getattr(child, "_handed_off_processes", ()) or ():
                sid = handed.get("session_id") if isinstance(handed, dict) else handed
                proc = process_registry.get(sid)
                if proc is None or proc.exit_code is None:
                    return None
        return {"sessions": [str(c.session_id) for c in children],
                "background_tools": "ended", "subwork": "ended"}
