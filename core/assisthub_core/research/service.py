"""Core-owned request/result persistence; no provider or filesystem IO here."""
import json
import uuid
from datetime import datetime, timezone
from .repository import transaction, dumps


class ResearchService:
    def __init__(self, store, owner, profile):
        if not owner or not profile:
            raise ValueError("trusted_scope_required")
        self.store, self.owner, self.profile = store, owner, profile

    def _row(self, conn, execution_id):
        row = conn.execute("SELECT * FROM research_requests WHERE execution_id=? AND owner=? AND profile=?",
                           (execution_id, self.owner, self.profile)).fetchone()
        if row is None:
            raise LookupError("research_unavailable")
        return row

    def create_research_request(self, operation, request_key, payload):
        if operation not in ("research_public", "inspect_github") or not isinstance(request_key, str) or not 0 < len(request_key) <= 256:
            raise ValueError("invalid_request")
        encoded = dumps(payload)
        with transaction(self.store) as conn:
            old = conn.execute("SELECT * FROM research_requests WHERE owner=? AND profile=? AND operation=? AND request_key=?",
                               (self.owner, self.profile, operation, request_key)).fetchone()
            if old:
                if old["input_json"] != encoded:
                    raise ValueError("idempotency_conflict")
                return {"execution_id": old["execution_id"], "created": False}
            eid = uuid.uuid4().hex
            conn.execute("INSERT INTO research_requests(execution_id,owner,profile,request_key,operation,input_json,state,created_at) VALUES(?,?,?,?,?,?,'pending',?)",
                         (eid, self.owner, self.profile, request_key, operation, encoded, datetime.now(timezone.utc).isoformat()))
            return {"execution_id": eid, "created": True}

    def begin_attempt(self, execution_id, expected_generation=0):
        # Explicit compare-and-swap also supports recovery after a dead worker.
        with transaction(self.store) as conn:
            row = self._row(conn, execution_id)
            if row["state"] not in ("pending", "running") or row["generation"] != expected_generation:
                raise ValueError("stale_attempt")
            attempt = uuid.uuid4().hex
            conn.execute("UPDATE research_requests SET state='running',generation=generation+1,attempt_id=? WHERE execution_id=?", (attempt, execution_id))
            conn.execute("INSERT INTO research_attempt_usage VALUES(?,?,?,NULL)", (execution_id, attempt, expected_generation + 1))
            return {"attempt_id": attempt, "generation": expected_generation + 1}

    def cancel_research_request(self, execution_id):
        with transaction(self.store) as conn:
            row = self._row(conn, execution_id)
            if row["state"] != "complete":
                conn.execute("UPDATE research_requests SET state='cancelled',generation=generation+1,attempt_id=NULL WHERE execution_id=?", (execution_id,))

    def attempt_active(self, execution_id, attempt_id, generation):
        with transaction(self.store) as conn:
            row = self._row(conn, execution_id)
            return row["state"] == "running" and row["attempt_id"] == attempt_id and row["generation"] == generation

    def record_research_result(self, execution_id, attempt_id, generation, result):
        if result.get("execution_id") != execution_id or result.get("status") not in ("ok", "partial", "unknown", "failed"):
            raise ValueError("invalid_result")
        encoded = dumps(result)
        with transaction(self.store) as conn:
            row = self._row(conn, execution_id)
            if row["state"] == "complete" and row["attempt_id"] == attempt_id and row["generation"] == generation:
                old = conn.execute("SELECT result_json FROM research_results WHERE execution_id=?", (execution_id,)).fetchone()
                if old[0] == encoded:
                    return
                raise ValueError("result_conflict")
            if row["state"] != "running" or row["attempt_id"] != attempt_id or row["generation"] != generation:
                raise ValueError("stale_attempt")
            conn.execute("INSERT INTO research_results VALUES(?,?,?)", (execution_id, encoded, datetime.now(timezone.utc).isoformat()))
            conn.execute("UPDATE research_requests SET state='complete' WHERE execution_id=?", (execution_id,))

    def record_usage_refs(self, execution_id, attempt_id, generation, usage_refs):
        # P2 owns usage ledger writes. Retain its references even for cancelled or
        # superseded attempts, without allowing their result to become current.
        if not isinstance(usage_refs, (list, tuple)) or any(not isinstance(x, str) for x in usage_refs):
            raise ValueError("invalid_usage_refs")
        with transaction(self.store) as conn:
            row = self._row(conn, execution_id)
            if type(generation) is not int or generation < 1 or generation > row["generation"]:
                raise ValueError("invalid_usage_generation")
            encoded = dumps(list(usage_refs))
            old = conn.execute("SELECT usage_refs_json FROM research_attempt_usage WHERE execution_id=? AND attempt_id=? AND generation=?", (execution_id, attempt_id, generation)).fetchone()
            if old is None:
                raise ValueError("unknown_usage_attempt")
            if old[0] is not None and old[0] != encoded:
                raise ValueError("usage_reference_conflict")
            conn.execute("UPDATE research_attempt_usage SET usage_refs_json=? WHERE execution_id=? AND attempt_id=?", (encoded, execution_id, attempt_id))

    def read_research_result(self, execution_id):
        with transaction(self.store) as conn:
            row = self._row(conn, execution_id)
            result = conn.execute("SELECT result_json FROM research_results WHERE execution_id=?", (execution_id,)).fetchone()
            if result:
                return json.loads(result[0])
            return {"execution_id": execution_id, "status": "unknown", "claims": [], "sources": [],
                    "coverage": {"gaps": [row["state"]]}, "unknowns": [row["state"]]}
