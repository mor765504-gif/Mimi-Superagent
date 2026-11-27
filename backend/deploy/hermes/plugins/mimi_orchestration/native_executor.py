"""Durable native facts on the gateway's existing SQLite connection.

All methods, including callbacks, run on the host event loop. Host migrations
install migration_sql(); construction never opens or migrates a database.
"""
import json
import uuid
import threading


def migration_sql():
    return (
        "CREATE TABLE IF NOT EXISTS mimi_native_bindings (attempt_id TEXT PRIMARY KEY, content TEXT NOT NULL, native_ref TEXT NOT NULL, phase TEXT NOT NULL, stop_id TEXT, result_ref TEXT, session_id TEXT)",
        "CREATE TABLE IF NOT EXISTS mimi_native_events (event_id TEXT PRIMARY KEY, attempt_id TEXT NOT NULL, native_seq INTEGER NOT NULL, payload TEXT NOT NULL, applied INTEGER NOT NULL DEFAULT 0, UNIQUE(attempt_id,native_seq))",
    )


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class NativeExecutor:
    def __init__(self, connection, bridge, record_native_event, input_adapter=None, *, lock=None):
        self.connection = connection
        self.lock = lock if lock is not None else threading.RLock()
        self.bridge = bridge
        self.record_native_event = record_native_event
        self.input_adapter = input_adapter
        bridge.attach(self)

    def _row(self, attempt_id):
        with self.lock:
            row = self.connection.execute(
                "SELECT content,native_ref,phase,stop_id,result_ref,session_id FROM mimi_native_bindings WHERE attempt_id=?", (attempt_id,)
            ).fetchone()
        if row is None:
            return None
        return dict(content=json.loads(row[0]), native_ref=json.loads(row[1]), phase=row[2], stop_id=row[3], result_ref=row[4], session_id=row[5])

    def _write(self, sql, args):
        # Never commit an unrelated caller transaction or launch before durable commit.
        with self.lock:
            if self.connection.in_transaction:
                raise RuntimeError("PERSISTENCE_FAILED: native operation inside caller transaction")
            with self.connection:
                self.connection.execute(sql, args)

    def preflight(self, execution_binding):
        return self.bridge.preflight(execution_binding)

    def capabilities(self, execution_binding=None):
        cap_fn = getattr(self.bridge, "capabilities", None)
        if callable(cap_fn):
            return cap_fn(execution_binding)
        return {
            "kind": "hermes",
            "backend_kind": "hermes",
            "live_input": self.input_adapter is not None,
            "resume": False,
            "native_session_id": True,
            "cancel_receipt": True,
        }

    async def ensure_started(self, attempt_id, basis, execution_binding):
        content = dict(basis=basis, execution_binding=execution_binding)
        serialized = _json(content)  # reject non-public values before crossing boundary
        row = self._row(attempt_id)
        if row and _json(row["content"]) != serialized:
            return {"status": "CONFLICT", "error": "IDEMPOTENCY_CONFLICT"}
        if row and row["phase"] not in ("WAIT_RESOURCE", "WAIT_CAPABILITY"):
            return self._reply(row)
        if row and row["stop_id"]:
            return {"status": "RECONCILING", "native_ref": row["native_ref"]}
        capability = self.bridge.preflight(execution_binding)
        if capability is not None:
            return capability
        if row is None:
            factory = getattr(self.bridge, "new_reference", None)
            native_ref = (factory() if factory is not None else
                          {"delegation_id": "mimi-" + uuid.uuid4().hex,
                           "instance_id": self.bridge.instance_id})
            self._write("INSERT INTO mimi_native_bindings(attempt_id,content,native_ref,phase) VALUES(?,?,?,?)",
                        (attempt_id, serialized, _json(native_ref), "BOUND"))
        else:
            native_ref = row["native_ref"]
            self._write("UPDATE mimi_native_bindings SET phase='BOUND' WHERE attempt_id=?", (attempt_id,))
        # No await between durable reservation and scheduling. Cancellation of the
        # caller cannot cancel the native launch or cause a duplicate launch.
        self.bridge.start(attempt_id, basis, execution_binding, native_ref)
        return {"status": "BOUND", "native_ref": native_ref, "result_ref": None}

    def _reply(self, row):
        phase = row["phase"]
        status = "TERMINAL" if phase == "TERMINAL" else phase if phase.startswith("WAIT_") else "BOUND"
        if phase == "UNKNOWN" or row["native_ref"]["instance_id"] != self.bridge.instance_id:
            status = "RECONCILING" if phase != "TERMINAL" else "TERMINAL"
        return {"status": status, "native_ref": row["native_ref"], "result_ref": row["result_ref"]}

    async def observe(self, attempt_id):
        row = self._row(attempt_id)
        if row is None:
            return {"status": "NOT_STARTED", "evidence_ref": "native:no-binding:" + attempt_id}
        await self.bridge.reconcile(attempt_id, row)
        row = self._row(attempt_id)
        phase = row["phase"]
        if phase in ("WAIT_USER", "WAIT_AUTH"):
            pass
        elif phase.startswith("WAIT_"):
            phase = "NOT_STARTED"
        elif phase != "TERMINAL" and row["native_ref"]["instance_id"] != self.bridge.instance_id:
            phase = "UNKNOWN"
        reply = {"status": phase, "native_ref": row["native_ref"], "result_ref": row["result_ref"],
                 "evidence_ref": "native:binding:" + attempt_id}
        if row.get("session_id"):
            reply["external_session_id"] = row["session_id"]
        return reply

    async def deliver(self, delivery_id, native_ref, input, basis):
        if self.input_adapter is None:
            return {"status": "CONFLICT", "error": "CAPABILITY_UNAVAILABLE: input adapter"}
        return await self.input_adapter.deliver(delivery_id, native_ref, input, basis)

    async def steer(self, attempt_id, native_ref, payload):
        row = self._row(attempt_id)
        if row is None or (native_ref is not None and row["native_ref"] != native_ref):
            return {"status": "UNKNOWN", "error": "NATIVE_BINDING_MISMATCH"}
        if row["phase"] == "TERMINAL":
            return {"status": "TARGET_ENDED", "native_ref": row["native_ref"]}
        bridge_steer = getattr(self.bridge, "steer", None)
        if callable(bridge_steer):
            return await bridge_steer(attempt_id, row["native_ref"], payload)
        caps = self.capabilities(row["content"].get("execution_binding"))
        if not caps.get("live_input"):
            return {"status": "CAPABILITY_UNAVAILABLE", "error": "CAPABILITY_UNAVAILABLE:live_input", "live_input": False}
        if self.input_adapter is not None:
            delivery_id = (payload or {}).get("delivery_id") or f"steer:{attempt_id}:{(payload or {}).get('seq', 1)}"
            basis = (payload or {}).get("basis") or row["content"].get("basis")
            msg = (payload or {}).get("input") or {
                "message_id": f"steer:{(payload or {}).get('seq', 1)}",
                "kind": "steer",
                "content_ref": dict(payload or {}),
            }
            return await self.input_adapter.deliver(delivery_id, row["native_ref"], msg, basis)
        return {"status": "CAPABILITY_UNAVAILABLE", "error": "CAPABILITY_UNAVAILABLE:live_input", "live_input": False}

    async def nudge(self, attempt_id, native_ref, payload):
        row = self._row(attempt_id)
        if row is None or row["native_ref"] != native_ref:
            return {"status": "UNKNOWN", "error": "NATIVE_BINDING_MISMATCH"}
        if row["phase"] == "TERMINAL":
            return {"status": "TARGET_ENDED", "native_ref": native_ref}
        bridge_nudge = getattr(self.bridge, "nudge", None)
        if callable(bridge_nudge):
            return await bridge_nudge(attempt_id, native_ref, payload)
        if self.input_adapter is not None:
            delivery_id = (payload or {}).get("delivery_id") or f"nudge:{attempt_id}:{(payload or {}).get('nudge_seq', 1)}"
            basis = (payload or {}).get("basis") or row["content"].get("basis")
            msg = {
                "message_id": f"nudge:{(payload or {}).get('nudge_seq', 1)}",
                "kind": "continuation_nudge",
                "content_ref": dict(payload or {}),
                "seq": (payload or {}).get("nudge_seq", 1),
            }
            return await self.input_adapter.deliver(delivery_id, native_ref, msg, basis)
        return {"status": "CAPABILITY_UNAVAILABLE", "error": "NUDGE_UNAVAILABLE"}

    async def request_stop(self, attempt_id, native_ref, stop_id):
        row = self._row(attempt_id)
        if row is None or row["native_ref"] != native_ref:
            return {"status": "UNKNOWN", "error": "NATIVE_BINDING_MISMATCH"}
        if row["phase"] == "TERMINAL":
            # Still signal retained background work; terminal is not quiet.
            self.bridge.stop(attempt_id)
            return {"status": "ALREADY_TERMINAL"}
        self._write("UPDATE mimi_native_bindings SET stop_id=COALESCE(stop_id,?),phase='STOPPING' WHERE attempt_id=?",
                    (stop_id, attempt_id))
        known = self.bridge.stop(attempt_id)
        if known:
            return {"status": "STOP_REQUESTED", "native_ref": native_ref}
        return {"status": "UNKNOWN", "error": "stop_unconfirmed", "native_ref": native_ref}

    async def recovery_snapshot(self, attempt_id):
        observation = await self.observe(attempt_id)
        events = self.read_events(attempt_id)
        return {**observation, "events": events, "native": self.bridge.snapshot(attempt_id),
                "unknown": [] if observation["status"] == "NOT_STARTED" else ["external_effects"]}

    def bind_session(self, attempt_id, session_id):
        row = self._row(attempt_id)
        self._write("UPDATE mimi_native_bindings SET session_id=? WHERE attempt_id=?", (session_id, attempt_id))
        return row["native_ref"]

    def waiting(self, attempt_id, status):
        self._write("UPDATE mimi_native_bindings SET phase=? WHERE attempt_id=? AND phase IN ('BOUND','STOPPING','RUNNING')", (status, attempt_id))

    @staticmethod
    def _is_placeholder_finish(evidence):
        if not isinstance(evidence, dict):
            return False
        if evidence.get("placeholder") is True or evidence.get("synthetic") is True:
            return True
        rid = str(evidence.get("receipt_id") or "").strip().lower()
        if rid.endswith((":placeholder", ":timeout", ":stalled")):
            return True
        receipt = evidence.get("receipt")
        if isinstance(receipt, dict):
            status = str(receipt.get("status") or "").strip().lower()
            if status in ("timeout", "timed_out", "stalled", "placeholder"):
                return True
            rows = receipt.get("results")
            if isinstance(rows, list) and rows and all(
                isinstance(r, dict) and str(r.get("status") or "").strip().lower() in ("timeout", "timed_out", "stalled", "placeholder")
                for r in rows
            ):
                return True
        return False

    def event(self, attempt_id, kind, evidence, fact_id=None):
        row = self._row(attempt_id)
        reference = row["native_ref"]
        effective_fact_id = fact_id
        if effective_fact_id is None and kind == "execution_finished" and self._is_placeholder_finish(evidence):
            rid_tag = str(evidence.get("receipt_id") or "stalled").strip()
            effective_fact_id = f"{kind}:placeholder:{rid_tag}"
        event_id = (reference.get("execution_id") or reference["delegation_id"]) + ":" + (effective_fact_id or kind)
        with self.lock:
            existing = self.connection.execute("SELECT payload,applied FROM mimi_native_events WHERE event_id=?", (event_id,)).fetchone()
            if existing:
                event = json.loads(existing[0])
                if existing[1]:
                    return event
            else:
                if self.connection.in_transaction:
                    raise RuntimeError("PERSISTENCE_FAILED: nested native transaction")
                with self.connection:
                    seq = self.connection.execute("SELECT COALESCE(MAX(native_seq),0)+1 FROM mimi_native_events WHERE attempt_id=?", (attempt_id,)).fetchone()[0]
                    event = dict(event_id=event_id, attempt_id=attempt_id, native_ref=row["native_ref"], native_seq=seq,
                                 kind=kind, evidence_ref=event_id, **evidence)
                    self.connection.execute("INSERT INTO mimi_native_events(event_id,attempt_id,native_seq,payload) VALUES(?,?,?,?)",
                                            (event_id, attempt_id, seq, _json(event)))
                    phase = {
                        "execution_started": "RUNNING",
                        "execution_finished": "TERMINAL",
                        "execution_error": "UNKNOWN",
                        "waiting_user": "WAIT_USER",
                        "waiting_auth": "WAIT_AUTH",
                    }.get(kind)
                    if phase:
                        if row["phase"] == "TERMINAL":
                            phase = "TERMINAL"
                        elif row["stop_id"] and kind == "execution_started":
                            phase = "STOPPING"
                        self.connection.execute("UPDATE mimi_native_bindings SET phase=?,result_ref=COALESCE(?,result_ref) WHERE attempt_id=?",
                                                (phase, evidence.get("result_ref"), attempt_id))
        # A's transaction is separate. Failure leaves durable unapplied evidence.
        self._project(event)
        return event

    def _project(self, event):
        try:
            self.record_native_event(event)
        except Exception:
            return False
        self._write("UPDATE mimi_native_events SET applied=1 WHERE event_id=?", (event["event_id"],))
        return True

    async def replay_events(self):
        with self.lock:
            rows = self.connection.execute("SELECT payload FROM mimi_native_events WHERE applied=0 ORDER BY rowid").fetchall()
        for row in rows:
            self._project(json.loads(row[0]))

    def read_events(self, attempt_id):
        with self.lock:
            return [json.loads(r[0]) for r in self.connection.execute(
                "SELECT payload FROM mimi_native_events WHERE attempt_id=? ORDER BY native_seq", (attempt_id,))]

    def read_native_result(self, delegation_id):
        with self.lock:
            exists = self.connection.execute("SELECT 1 FROM sqlite_master WHERE name='async_delegations'").fetchone()
            if not exists:
                return None
            return self.connection.execute(
                "SELECT state,result_json FROM async_delegations WHERE delegation_id=?", (delegation_id,)).fetchone()
